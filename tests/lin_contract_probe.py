"""Mission 06 contract probe: runs Lin's REAL file-intelligence layer.

Executed as a SUBPROCESS inside a detached git worktree of
``agent/lin-platform`` at an exact SHA (read-only inspection: his tree is
never merged, never modified). The probe boots HIS real app (his Settings,
his migrations, his FileIntake, his tools, his registry) through
TestClient, drives genuine files through the real HTTP surface, and prints
a JSON report on stdout.

The report is consumed by ``tests/test_lin_contract_m06.py`` on Zhimski's
branch to prove the published contracts his peers rely on:

- exact tool names, statuses and required permission scopes;
- file.image.analyze response fields and the vision-CONSENT default;
- ownership isolation (cross-user 404), unauthenticated 401, non-image 422;
- real OCR provenance on a genuinely labelled chart image;
- honest unavailable state when the OCR engine is missing;
- pdf/document extraction anchor shapes (page/sheet/row/line).

Usage (from the worktree root):
    python <probe_path> <case> [work_dir]
Cases: tools_inventory | image_analyze | image_no_ocr | pdf_extract |
       xlsx_extract | txt_extract
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
from pathlib import Path


def _settings(work_dir: str):
    from moneypulator.config import Settings

    return Settings(
        environment="test",
        database_url=f"sqlite:///{work_dir}/platform.db",
        secret_key="probe-secret-key-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1000,
        rate_limit_window_seconds=60,
        log_level="warning",
        tool_timeout_seconds=30.0,
    )


def _make_user(app, username: str) -> dict:
    from moneypulator.events.ambient import bind_session

    sf = app.state.session_factory
    sec = app.state.security
    with sf() as db:
        with bind_session(db):
            user = sec.create_user(db, username=username)
            key, token = sec.create_api_key(
                db, user_id=user.id, label=f"{username}-key"
            )
        db.commit()
        return {"user_id": user.id, "username": username, "token": token}


def _auth(user: dict) -> dict:
    return {"Authorization": f"Bearer {user['token']}"}


def _chart_png() -> bytes:
    """A genuinely labelled chart image (real matplotlib render)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    closes = [1.0840 + 0.0008 * i for i in range(30)]
    fig, ax = plt.subplots(figsize=(9, 5), dpi=100)
    for i, close in enumerate(closes):
        prev = closes[i - 1] if i else close - 0.0004
        color = "green" if close >= prev else "red"
        ax.plot([i, i], [min(prev, close) - 0.0002, max(prev, close) + 0.0002],
                color=color, linewidth=2)
        ax.plot([i - 0.35, i + 0.35], [prev, prev], color=color, linewidth=4)
        ax.plot([i - 0.35, i + 0.35], [close, close], color=color, linewidth=4)
    ax.set_title("EURUSD H1", fontsize=22)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


def _terms_pdf() -> bytes:
    """A real PDF with embedded text (reportlab)."""
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.setFont("Helvetica", 11)
    lines = [
        "EURUSD Standard Account Terms",
        "contract size 100000",
        "tick size 0.00001",
        "pip size 0.0001",
        "leverage 1:30",
    ]
    y = 800
    for line in lines:
        c.drawString(72, y, line)
        y -= 16
    c.showPage()
    c.save()
    return buf.getvalue()


def _terms_xlsx() -> bytes:
    import openpyxl

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Terms"
    sheet.append(["term", "value"])
    sheet.append(["contract size", "100000"])
    sheet.append(["tick size", "0.00001"])
    buf = io.BytesIO()
    workbook.save(buf)
    return buf.getvalue()


def main() -> int:
    case = sys.argv[1]
    work_dir = sys.argv[2] if len(sys.argv) > 2 else tempfile.mkdtemp()
    Path(work_dir).mkdir(parents=True, exist_ok=True)

    from fastapi.testclient import TestClient

    from moneypulator.app import create_app

    app = create_app(_settings(work_dir))
    report: dict = {"case": case, "probe": "zhimski-m06", "checks": {}}

    if case == "tools_inventory":
        with TestClient(app) as client:
            alice = _make_user(app, "probe_alice")
            response = client.get("/api/v1/tools", headers=_auth(alice))
            tools = {
                t["name"]: {
                    "status": t["status"],
                    "required_permissions": t.get("required_permissions"),
                }
                for t in response.json()
            }
            report["checks"]["tools"] = {
                name: tools.get(name) for name in (
                    "file.image.analyze", "file.list",
                    "file.pdf.extract", "file.document.extract",
                )
            }
            report["checks"]["tools_route_status"] = response.status_code
    elif case in ("image_analyze", "image_no_ocr"):
        with TestClient(app) as client:
            alice = _make_user(app, "probe_alice")
            bob = _make_user(app, "probe_bob")
            upload = client.post(
                "/api/v1/files", headers=_auth(alice),
                files={"file": ("chart.png", _chart_png())},
            )
            report["checks"]["upload_status"] = upload.status_code
            file_id = upload.json()["file_id"]

            default_call = client.post(
                "/api/v1/tools/file.image.analyze/invoke",
                headers=_auth(alice),
                json={"input": {"file_id": file_id}},
            )
            report["checks"]["default_vision_omitted"] = {
                "status": default_call.status_code,
                "output": default_call.json().get("output"),
            }
            consent_call = client.post(
                "/api/v1/tools/file.image.analyze/invoke",
                headers=_auth(alice),
                json={"input": {"file_id": file_id, "vision": True}},
            )
            report["checks"]["vision_true"] = {
                "status": consent_call.status_code,
                "routing_disclosure":
                    consent_call.json().get("output", {}).get("routing_disclosure"),
            }
            cross_user = client.post(
                "/api/v1/tools/file.image.analyze/invoke",
                headers=_auth(bob),
                json={"input": {"file_id": file_id}},
            )
            report["checks"]["cross_user_status"] = cross_user.status_code
            unauth = client.post(
                "/api/v1/tools/file.image.analyze/invoke",
                json={"input": {"file_id": file_id}},
            )
            report["checks"]["unauthenticated_status"] = unauth.status_code
            bad_type = client.post(
                "/api/v1/files", headers=_auth(alice),
                files={"file": ("notes.txt", b"plain text bytes")},
            )
            text_id = bad_type.json().get("file_id")
            non_image = client.post(
                "/api/v1/tools/file.image.analyze/invoke",
                headers=_auth(alice),
                json={"input": {"file_id": text_id}},
            ) if text_id else None
            report["checks"]["non_image_status"] = (
                non_image.status_code if non_image is not None else None
            )
            listing = client.post(
                "/api/v1/tools/file.list/invoke", headers=_auth(alice),
                json={"input": {}},
            )
            report["checks"]["file_list"] = {
                "status": listing.status_code,
                "count": listing.json().get("output", {}).get("count"),
            }
    elif case == "pdf_extract":
        with TestClient(app) as client:
            alice = _make_user(app, "probe_alice")
            upload = client.post(
                "/api/v1/files", headers=_auth(alice),
                files={"file": ("terms.pdf", _terms_pdf())},
            )
            file_id = upload.json()["file_id"]
            result = client.post(
                "/api/v1/tools/file.pdf.extract/invoke", headers=_auth(alice),
                json={"input": {"file_id": file_id}},
            )
            report["checks"]["pdf_extract"] = {
                "status": result.status_code,
                "output": result.json().get("output"),
            }
    elif case == "xlsx_extract":
        with TestClient(app) as client:
            alice = _make_user(app, "probe_alice")
            upload = client.post(
                "/api/v1/files", headers=_auth(alice),
                files={"file": ("terms.xlsx", _terms_xlsx())},
            )
            file_id = upload.json()["file_id"]
            result = client.post(
                "/api/v1/tools/file.document.extract/invoke",
                headers=_auth(alice),
                json={"input": {"file_id": file_id}},
            )
            report["checks"]["xlsx_extract"] = {
                "status": result.status_code,
                "output": result.json().get("output"),
            }
    elif case == "txt_extract":
        with TestClient(app) as client:
            alice = _make_user(app, "probe_alice")
            upload = client.post(
                "/api/v1/files", headers=_auth(alice),
                files={"file": ("rules.txt", b"buy when RSI(14) < 30\n"
                                          b"stop loss 2 * ATR(14)\n")},
            )
            file_id = upload.json()["file_id"]
            result = client.post(
                "/api/v1/tools/file.document.extract/invoke",
                headers=_auth(alice),
                json={"input": {"file_id": file_id}},
            )
            report["checks"]["txt_extract"] = {
                "status": result.status_code,
                "output": result.json().get("output"),
            }
    else:
        report["error"] = f"unknown case {case!r}"

    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
