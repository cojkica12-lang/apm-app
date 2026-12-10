import { useState } from "react";
import { Download, FileText, Printer, X } from "lucide-react";
import type { ReportResponse } from "../types";

interface ReportModalProps {
  report: ReportResponse;
  onClose: () => void;
}

export function ReportModal({ report, onClose }: ReportModalProps) {
  const [tab, setTab] = useState<"preview" | "markdown">("preview");

  const downloadFile = (content: string, filename: string, mime: string) => {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handlePrint = () => {
    const win = window.open("", "_blank", "width=960,height=800");
    if (!win) return;
    win.document.write(report.html);
    win.document.close();
    win.focus();
    setTimeout(() => win.print(), 250);
  };

  const safeSlug = report.region_name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "");

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-card">
        <div className="modal-header">
          <div className="modal-title-group">
            <FileText size={18} className="accent-icon" />
            <div>
              <h3>{report.title}</h3>
              <span className="modal-subtitle">
                {report.region_name} &bull; {report.generated_at}
              </span>
            </div>
          </div>
          <div className="modal-actions">
            <button
              type="button"
              className={`btn-tab ${tab === "preview" ? "active" : ""}`}
              onClick={() => setTab("preview")}
            >
              HTML Preview
            </button>
            <button
              type="button"
              className={`btn-tab ${tab === "markdown" ? "active" : ""}`}
              onClick={() => setTab("markdown")}
            >
              Markdown
            </button>
            <button
              type="button"
              className="btn-secondary"
              onClick={() =>
                downloadFile(report.markdown, `${safeSlug || "apm"}-report.md`, "text/markdown")
              }
            >
              <Download size={14} /> .MD
            </button>
            <button
              type="button"
              className="btn-secondary"
              onClick={() =>
                downloadFile(report.html, `${safeSlug || "apm"}-report.html`, "text/html")
              }
            >
              <Download size={14} /> .HTML
            </button>
            <button type="button" className="btn-primary" onClick={handlePrint}>
              <Printer size={14} /> Print / PDF
            </button>
            <button type="button" className="btn-icon" onClick={onClose} title="Close">
              <X size={18} />
            </button>
          </div>
        </div>

        <div className="modal-body">
          {tab === "preview" ? (
            <iframe
              title="Archaeological Report Preview"
              srcDoc={report.html}
              className="report-iframe"
            />
          ) : (
            <pre className="report-markdown">{report.markdown}</pre>
          )}
        </div>
      </div>
    </div>
  );
}
