"""z-ai CLI adapter process lifecycle, adversarial output and stress tests.

Mission 05 §1: subprocess timeouts (real process-group kill), output-size
caps, malformed JSON/shape handling, credential/environment hygiene,
concurrent calls and temporary-file cleanup on every path.

The ``z-ai`` binary used here is a TEST DOUBLE: a shell script generated
per test (clearly named ``z-ai``, living only in a pytest tmp bin dir
placed at the head of PATH). No production path is stubbed.
"""

from __future__ import annotations

import json
import os
import stat
import textwrap
import threading
import time
from pathlib import Path

import pytest

from moneypulator.ai.contracts import (
    AIErrorCode,
    CompletionRequest,
    ModelCapability,
    ModelDescriptor,
)
from moneypulator.ai.providers.zai_cli import ZAICLIError, ZAICLIProvider
from moneypulator.config import Settings

# --------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------- #

_CHAT_MODEL = ModelDescriptor(
    model_id="fake-chat",
    provider="zai",
    kind="zai_cli",
    capabilities=frozenset({ModelCapability.REASONING}),
    free_tier=True,
    context_limit_tokens=None,
    source="test fixture",
    priority=10,
)

_REQUEST = CompletionRequest(
    messages=[
        {"role": "system", "content": "be brief"},
        {"role": "user", "content": "hello"},
    ],
    capabilities=frozenset({ModelCapability.REASONING}),
)


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        secret_key="test-only-secret-key-value-never-real",
        ai_work_dir=str(tmp_path / "ai-work"),
    )


def _install_fake_cli(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, body: str
) -> Path:
    """Write a test-double ``z-ai`` script and put its dir first on PATH."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    script = bin_dir / "z-ai"
    script.write_text(textwrap.dedent(body))
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    return script


def _good_payload() -> dict:
    return {
        "model": "fake-chat",
        "choices": [
            {"message": {"content": "hi there"}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
        "request_id": "req_test_1",
    }


def _success_body(payload: dict | None = None, *, out_env: str | None = None,
                  argv_path: str | None = None) -> str:
    payload_json = json.dumps(payload if payload is not None else _good_payload())
    extras = ""
    if out_env:
        extras += f"\n    env > {out_env}"
    if argv_path:
        extras += f'\n    echo "$@" > {argv_path}'
    return f"""\
    #!/usr/bin/env bash
    # TEST DOUBLE: fake z-ai CLI (tests/test_zai_cli_adapter.py only){extras}
    out=""
    while [ $# -gt 0 ]; do
      case "$1" in
        --output) out="$2"; shift 2 ;;
        *) shift ;;
      esac
    done
    printf '%s' '{payload_json}' > "$out"
    """


def _workdir_files(settings: Settings) -> list[str]:
    root = Path(settings.ai_work_dir)
    if not root.exists():
        return []
    return [p.name for p in root.iterdir()]


# --------------------------------------------------------------------- #
# Success and parsing
# --------------------------------------------------------------------- #


class TestAdapterSuccess:
    def test_success_parses_result_and_cleans_temp_file(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        settings = _settings(tmp_path)
        _install_fake_cli(
            monkeypatch, tmp_path, _success_body(out_env=str(tmp_path / "env.txt"))
        )
        provider = ZAICLIProvider(settings)
        result = provider.complete(_CHAT_MODEL, _REQUEST)

        assert result.text == "hi there"
        assert result.provider == "zai"
        assert result.model_id == "fake-chat"
        assert result.usage.prompt_tokens == 5
        assert result.provider_request_id == "req_test_1"
        assert provider.last_latency_ms is not None
        assert provider.last_success_at is not None
        assert _workdir_files(settings) == []  # no temp-file leak

    def test_environment_allowlist_excludes_platform_secrets(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """No MONEYPULATOR_* variable may reach the subprocess env."""
        monkeypatch.setenv("MONEYPULATOR_SECRET_KEY", "super-secret-never-leak")
        monkeypatch.setenv("MONEYPULATOR_DATABASE_URL", "sqlite:///leak.db")
        settings = _settings(tmp_path)
        env_out = tmp_path / "env.txt"
        _install_fake_cli(monkeypatch, tmp_path, _success_body(out_env=str(env_out)))
        ZAICLIProvider(settings).complete(_CHAT_MODEL, _REQUEST)

        child_env = env_out.read_text()
        assert "super-secret-never-leak" not in child_env
        assert "leak.db" not in child_env
        assert "MONEYPULATOR_" not in child_env
        assert "PATH=" in child_env  # the allowlisted essentials survive

    def test_argv_carries_user_content_but_never_secrets(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("MONEYPULATOR_SECRET_KEY", "super-secret-never-leak")
        settings = _settings(tmp_path)
        argv_out = tmp_path / "argv.txt"
        _install_fake_cli(monkeypatch, tmp_path, _success_body(argv_path=str(argv_out)))
        ZAICLIProvider(settings).complete(_CHAT_MODEL, _REQUEST)

        argv = argv_out.read_text()
        assert "hello" in argv  # user content travels via argv by design
        assert "super-secret-never-leak" not in argv

    def test_status_operational_with_cli_present(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _install_fake_cli(monkeypatch, tmp_path, _success_body())
        assert ZAICLIProvider(_settings(tmp_path)).status().value == "operational"


# --------------------------------------------------------------------- #
# Failure modes
# --------------------------------------------------------------------- #


class TestAdapterFailures:
    def test_missing_binary_is_unavailable(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        # An empty PATH dir: which("z-ai") finds nothing anywhere.
        empty_bin = tmp_path / "empty-bin"
        empty_bin.mkdir()
        monkeypatch.setenv("PATH", str(empty_bin))
        provider = ZAICLIProvider(_settings(tmp_path))
        assert provider.status().value == "unavailable"
        with pytest.raises(ZAICLIError) as excinfo:
            provider.complete(_CHAT_MODEL, _REQUEST)
        assert excinfo.value.code == "unavailable"

    def test_nonzero_exit_with_rate_limit_body(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _install_fake_cli(
            monkeypatch,
            tmp_path,
            """\
            #!/usr/bin/env bash
            # TEST DOUBLE: rate-limited fake z-ai CLI
            echo 'Error: Too many requests' >&2
            exit 1
            """,
        )
        with pytest.raises(ZAICLIError) as excinfo:
            ZAICLIProvider(_settings(tmp_path)).complete(_CHAT_MODEL, _REQUEST)
        assert excinfo.value.code == "rate_limited"

    def test_timeout_kills_process_group_including_children(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        child_pid_file = tmp_path / "child.pid"
        _install_fake_cli(
            monkeypatch,
            tmp_path,
            f"""\
            #!/usr/bin/env bash
            # TEST DOUBLE: hanging fake z-ai CLI with an orphan child
            sleep 60 &
            echo $! > {child_pid_file}
            sleep 60
            """,
        )
        request = CompletionRequest(
            messages=[{"role": "user", "content": "x"}], timeout_seconds=1.0
        )
        provider = ZAICLIProvider(_settings(tmp_path))
        t0 = time.monotonic()
        with pytest.raises(ZAICLIError) as excinfo:
            provider.complete(_CHAT_MODEL, request)

        assert excinfo.value.code == AIErrorCode.AI_TIMEOUT
        assert time.monotonic() - t0 < 10  # bounded, not the full sleep
        # The child the CLI spawned must be dead too (group kill):
        child_pid = int(child_pid_file.read_text().strip())
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(child_pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            pytest.fail("orphan child survived the process-group kill")
        assert _workdir_files(_settings(tmp_path)) == []

    def test_malformed_json_is_invalid_response(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _install_fake_cli(
            monkeypatch,
            tmp_path,
            """\
            #!/usr/bin/env bash
            # TEST DOUBLE: fake z-ai CLI emitting garbage
            out=""
            while [ $# -gt 0 ]; do
              case "$1" in
                --output) out="$2"; shift 2 ;;
                *) shift ;;
              esac
            done
            printf 'not json at all' > "$out"
            """,
        )
        with pytest.raises(ZAICLIError) as excinfo:
            ZAICLIProvider(_settings(tmp_path)).complete(_CHAT_MODEL, _REQUEST)
        assert excinfo.value.code == AIErrorCode.AI_INVALID_RESPONSE

    def test_non_dict_json_is_invalid_response(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _install_fake_cli(monkeypatch, tmp_path, _success_body(payload=[1, 2, 3]))
        with pytest.raises(ZAICLIError) as excinfo:
            ZAICLIProvider(_settings(tmp_path)).complete(_CHAT_MODEL, _REQUEST)
        assert excinfo.value.code == AIErrorCode.AI_INVALID_RESPONSE

    def test_oversized_output_is_rejected_without_full_read(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """A runaway CLI writing >2 MiB must be classified, not slurped."""
        _install_fake_cli(
            monkeypatch,
            tmp_path,
            """\
            #!/usr/bin/env bash
            # TEST DOUBLE: fake z-ai CLI writing a huge output file
            out=""
            while [ $# -gt 0 ]; do
              case "$1" in
                --output) out="$2"; shift 2 ;;
                *) shift ;;
              esac
            done
            head -c 3000000 /dev/zero > "$out"
            """,
        )
        with pytest.raises(ZAICLIError) as excinfo:
            ZAICLIProvider(_settings(tmp_path)).complete(_CHAT_MODEL, _REQUEST)
        assert excinfo.value.code == AIErrorCode.AI_INVALID_RESPONSE
        assert "exceeds" in excinfo.value.message

    @pytest.mark.parametrize(
        "payload",
        [
            {"choices": []},
            {"choices": ["not-an-object"]},
            {"choices": [{"message": "not-a-dict"}]},
            {"choices": [{"message": {"content": ""}}]},
            {"choices": [{"message": {"content": 123}}]},
            {},
        ],
        ids=[
            "no-choices",
            "choice-not-object",
            "message-not-object",
            "empty-content",
            "content-not-string",
            "empty-object",
        ],
    )
    def test_adversarial_shapes_are_invalid_response(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, payload: dict
    ) -> None:
        _install_fake_cli(monkeypatch, tmp_path, _success_body(payload=payload))
        with pytest.raises(ZAICLIError) as excinfo:
            ZAICLIProvider(_settings(tmp_path)).complete(_CHAT_MODEL, _REQUEST)
        assert excinfo.value.code == AIErrorCode.AI_INVALID_RESPONSE

    def test_exit_zero_but_missing_output_file(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _install_fake_cli(
            monkeypatch,
            tmp_path,
            """\
            #!/usr/bin/env bash
            # TEST DOUBLE: fake z-ai CLI that writes nothing
            exit 0
            """,
        )
        with pytest.raises(ZAICLIError) as excinfo:
            ZAICLIProvider(_settings(tmp_path)).complete(_CHAT_MODEL, _REQUEST)
        assert excinfo.value.code == "provider_failure"


# --------------------------------------------------------------------- #
# Concurrency and cleanup
# --------------------------------------------------------------------- #


class TestAdapterConcurrency:
    def test_concurrent_calls_all_succeed_without_temp_leaks(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _install_fake_cli(
            monkeypatch,
            tmp_path,
            """\
            #!/usr/bin/env bash
            # TEST DOUBLE: slow-ish fake z-ai CLI for concurrency stress
            out=""
            while [ $# -gt 0 ]; do
              case "$1" in
                --output) out="$2"; shift 2 ;;
                *) shift ;;
              esac
            done
            sleep 0.2
            printf '{"model":"m","choices":[{"message":{"content":"ok"},\
"finish_reason":"stop"}],"usage":{"prompt_tokens":1,"completion_tokens":1}}' > "$out"
            """,
        )
        settings = _settings(tmp_path)
        provider = ZAICLIProvider(settings)
        results: list[str] = []
        errors: list[str] = []
        lock = threading.Lock()

        def call(i: int) -> None:
            try:
                result = provider.complete(
                    _CHAT_MODEL,
                    CompletionRequest(
                        messages=[{"role": "user", "content": f"msg {i}"}]
                    ),
                )
                with lock:
                    results.append(result.text)
            except Exception as exc:  # noqa: BLE001 - recorded, asserted
                with lock:
                    errors.append(str(exc)[:100])

        threads = [threading.Thread(target=call, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)

        assert errors == []
        assert sorted(results) == ["ok"] * 8
        assert _workdir_files(settings) == []  # no temp-file collisions/leaks

    def test_temp_files_cleaned_on_every_failure_path(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        for body in (
            "#!/usr/bin/env bash\n# TEST DOUBLE: exits nonzero\necho boom >&2\nexit 3\n",
            _success_body(payload={"choices": []}),
        ):
            _install_fake_cli(monkeypatch, tmp_path, body)
            settings = _settings(tmp_path)
            with pytest.raises(ZAICLIError):
                ZAICLIProvider(settings).complete(_CHAT_MODEL, _REQUEST)
            assert _workdir_files(settings) == []
