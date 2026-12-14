"""Replace one plain SVG text node, retaining every other byte."""
import argparse
from pathlib import Path
from xml.sax.saxutils import escape
import xml.etree.ElementTree as ET
import re
from apparatus_route import Issues, export_and_verify, write_json, sha256_file

def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("svg", "old", "new", "source", "out"):
        cli.add_argument("--" + key, required=True)
    a = cli.parse_args()
    data = Path(a.svg).read_bytes()
    raw = data.decode("utf8")
    if re.search(r"<!|<\?(?!xml\s)|url\(\s*[^#]|@import", raw, re.I):
        cli.error("Only simple self-contained SVG is accepted")
    root = ET.fromstring(data)
    if root.tag != "{http://www.w3.org/2000/svg}svg":
        cli.error("Expected SVG")
    for node in root.iter():
        if node.tag.split("}")[-1].lower() in ("image","script","foreignobject","use","animate","set") or any(k.split("}")[-1].lower().startswith(("on","href","base")) for k in node.attrib):
            cli.error("Unsupported active or external content")
    w,h = [float(root.get(k,"0")) for k in ("width","height")]
    if not (0 < w <= 6000 and 0 < h <= 6000 and w*h <= 12000000):
        cli.error("Expected numeric pixel dimensions within preview budget")
    token = ">" + escape(a.old) + "<"
    hits = [n for n in root.iter() if n.tag.split("}")[-1] in ("text","tspan") and not len(n) and n.text == a.old]
    if len(hits)!=1 or raw.count(token)!=1 or not a.new.strip() or not a.source.strip() or a.old==a.new:
        cli.error("Need exactly one literal text node, a different label and source")
    hits[0].text = a.new
    edited = raw.replace(token, ">" + escape(a.new) + "<").encode("utf8")
    if ET.tostring(root) != ET.tostring(ET.fromstring(edited)):
        cli.error("Unexpected structural change")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=False)
    (out/"original.svg").write_bytes(data)
    svg = out/"edited.svg"
    svg.write_bytes(edited)
    write_json(out/"changes.json",dict(old=a.old,new=a.new,source=a.source,original=sha256_file(out/"original.svg"),edited=sha256_file(svg),byte_offset=data.index(token.encode())+1))
    issues = Issues()
    report = export_and_verify(svg,out/"edited.png",out/"edited.pdf",out,issues)
    write_json(out/"export_report.json",dict(report,issues=issues.items))
    return int(bool(issues.errors))

if __name__ == "__main__":
    raise SystemExit(main())
