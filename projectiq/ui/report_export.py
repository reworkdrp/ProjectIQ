"""Save analysis reports as HTML (Free: basic) or professional HTML/PDF (Pro)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMarginsF, QSizeF
from PySide6.QtGui import QPageLayout, QPageSize, QPdfWriter, QTextDocument
from PySide6.QtWidgets import QFileDialog, QWidget

from ..core.licensing import get_license
from ..core.paths import reports_dir
from ..core.reporting import report_html
from .state import state


def markdown_to_html(md: str) -> str:
    doc = QTextDocument()
    doc.setMarkdown(md or "")
    h = doc.toHtml()
    start, end = h.find("<body"), h.rfind("</body>")
    if start >= 0 and end > start:
        h = h[h.find(">", start) + 1:end]
    return h


def pro_extras(report: dict, ai_markdown: str | None = None) -> dict:
    from ..core.predict import predict_slowdowns, prioritise, render_recommendations
    ex = {"priorities": prioritise(report), "predictions": predict_slowdowns(report),
          "render_recs": render_recommendations(report)}
    if ai_markdown:
        ex["ai_html"] = markdown_to_html(ai_markdown)
    return ex


def write_pdf(html_text: str, path: str) -> None:
    doc = QTextDocument()
    doc.setHtml(html_text)
    w = QPdfWriter(path)
    w.setPageSize(QPageSize(QPageSize.A4))
    w.setPageMargins(QMarginsF(14, 14, 14, 14), QPageLayout.Millimeter)
    w.setResolution(144)
    doc.setPageSize(QSizeF(w.width(), w.height()))
    doc.print_(w)


def export_report(parent: QWidget, report: dict, ai_markdown: str | None = None) -> str | None:
    pro = get_license().has("pro_reports")
    stem = Path(report["path"].replace("resolve://", "")).stem
    kind = "ProjectIQ professional report" if pro else "ProjectIQ report"
    default = str(reports_dir() / f"{stem} - {kind}.{'pdf' if pro else 'html'}")
    filt = "PDF document (*.pdf);;HTML report (*.html)" if pro else "HTML report (*.html)"
    f, chosen = QFileDialog.getSaveFileName(parent, "Export report", default, filt)
    if not f:
        return None
    if pro and "PDF" in chosen and not f.lower().endswith(".pdf"):
        f += ".pdf"
    elif not f.lower().endswith((".html", ".pdf")):
        f += ".html"
    html_text = report_html(report, pro=pro, extras=pro_extras(report, ai_markdown) if pro else None)
    if f.lower().endswith(".pdf"):
        write_pdf(html_text, f)
    else:
        Path(f).write_text(html_text, encoding="utf-8")
    state.toast.emit(f"Report saved: {Path(f).name}", "good")
    return f
