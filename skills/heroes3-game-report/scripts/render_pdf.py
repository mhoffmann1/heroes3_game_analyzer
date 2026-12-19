#!/usr/bin/env python3
"""Check local HTML layout and atomically render a PDF with offline Chrome."""
import argparse
import html
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

CHECK = r"""
<script>
window.addEventListener('load', () => {
  const problems = [];
  const viewport = document.documentElement.clientWidth;
  if (document.documentElement.scrollWidth > viewport+3) problems.push('Document overflows horizontally');
  document.querySelectorAll('.page').forEach((page,i) => {
    const content=page.querySelector('.content'), footer=page.querySelector('.footer');
    if (content && footer && content.getBoundingClientRect().bottom > footer.getBoundingClientRect().top+1)
      problems.push('Page '+(i+1)+': content overlaps footer');
  });
  document.querySelectorAll('svg').forEach((svg,i) => {
    const v=svg.viewBox.baseVal;
    if (!v.width || !v.height) return;
    svg.querySelectorAll('text').forEach(t => {
      const b=t.getBBox();
      if (b.x < v.x-2 || b.y < v.y-2 || b.x+b.width > v.x+v.width+2 || b.y+b.height > v.y+v.height+2)
        problems.push('SVG '+(i+1)+': out-of-bounds label '+t.textContent);
    });
    if (svg.getBoundingClientRect().height > 950) problems.push('SVG '+(i+1)+': too tall for one A4 page');
  });
  document.querySelectorAll('img').forEach(img => {
    if (!img.complete || !img.naturalWidth) problems.push('Missing image: '+img.getAttribute('src'));
  });
  const output=document.createElement('pre'); output.id='skill-layout-check'; output.hidden=true;
  output.textContent=JSON.stringify({problems,figures:document.querySelectorAll('svg').length});
  document.body.appendChild(output);
});
</script>
"""


def browser_command(browser, profile, no_sandbox):
    args = [browser, "--headless", "--disable-gpu", "--disable-dev-shm-usage",
            "--disable-background-networking", "--disable-component-update", "--disable-extensions",
            "--no-first-run", "--allow-file-access-from-files", f"--user-data-dir={profile}"]
    if no_sandbox:
        args.append("--no-sandbox")
    return args


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--html", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--browser")
    p.add_argument("--browser-no-sandbox", action="store_true")
    p.add_argument("--preview-dir", type=Path)
    args = p.parse_args()
    browser = args.browser or next((v for n in ["google-chrome", "chromium", "chromium-browser", "google-chrome-stable"] if (v := shutil.which(n))), None)
    if not browser:
        raise SystemExit("Chrome/Chromium not found; supply --browser or use another installed PDF renderer.")
    source = args.html.resolve()
    destination = args.output.resolve()
    if source == destination:
        raise SystemExit("HTML source and PDF output must differ")
    document = source.read_text(encoding="utf-8")
    if re.search(r'<(?:script|link)[^>]+(?:src|href)=[\"\']https?://', document, re.I):
        raise SystemExit("Embed scripts/styles locally before rendering an offline report.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Keep relative local images/styles valid in the temporary document.
    base = f'<base href="{html.escape(source.parent.as_uri()+"/", quote=True)}">'
    document = re.sub(r"<head(?:\s[^>]*)?>", lambda m: m[0]+base, document, count=1, flags=re.I)
    if re.search(r"</body>", document, re.I):
        document = re.sub(r"</body>", CHECK+"</body>", document, count=1, flags=re.I)
    else:
        document += CHECK
    result = {"pdf": str(destination), "notes": []}
    with tempfile.TemporaryDirectory(prefix="h3-report-") as temporary:
        tmp = Path(temporary)
        local = tmp/"report.html"
        local.write_text(document, encoding="utf-8")
        command = browser_command(browser, tmp/"profile", args.browser_no_sandbox)

        def run(options):
            proc = subprocess.run(command+options+[local.as_uri()], capture_output=True, text=True, timeout=120)
            if proc.returncode:
                raise RuntimeError(f"Chrome failed ({proc.returncode}): {proc.stderr[-1800:]}")
            return proc

        proc = run(["--dump-dom"])
        match = re.search(r'<pre id="skill-layout-check"[^>]*>(.*?)</pre>', proc.stdout, re.S)
        if not match:
            raise RuntimeError("Layout check did not run; PDF was not replaced")
        checked = json.loads(html.unescape(match[1]))
        if checked["problems"]:
            raise RuntimeError("Fix layout before PDF rendering:\n"+"\n".join(checked["problems"]))
        pdf = tmp/"report.pdf"
        run(["--print-to-pdf-no-header", "--no-pdf-header-footer", f"--print-to-pdf={pdf}"])
        data = pdf.read_bytes()
        if not data.startswith(b"%PDF-") or len(data)<1000:
            raise RuntimeError("Invalid PDF output; previous destination preserved")
        count = len(re.findall(rb"/Type\s*/Page\b", data))
        if shutil.which("pdftk"):
            meta = subprocess.check_output(["pdftk", str(pdf), "dump_data_utf8"], text=True, timeout=30)
            m = re.search(r"NumberOfPages:\s*(\d+)", meta)
            if m:
                count = int(m[1])
        if not count:
            raise RuntimeError("Could not verify PDF page count")
        if args.preview_dir:
            if shutil.which("gs"):
                args.preview_dir.mkdir(parents=True, exist_ok=True)
                pattern = str(args.preview_dir.resolve()/"page-%03d.png")
                subprocess.run(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m", "-r85", f"-sOutputFile={pattern}", str(pdf)], check=True, capture_output=True, timeout=180)
                result["preview_directory"] = str(args.preview_dir.resolve())
            else:
                result["notes"].append("Ghostscript unavailable; inspect the PDF with another renderer.")
        # Stage on the destination filesystem for an atomic replacement.
        with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".pdf", delete=False) as staged:
            staged.write(data)
            staged_path = Path(staged.name)
        try:
            staged_path.chmod(0o644)
            staged_path.replace(destination)
        finally:
            staged_path.unlink(missing_ok=True)
        result.update(pages=count, figures=checked["figures"], bytes=len(data))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
