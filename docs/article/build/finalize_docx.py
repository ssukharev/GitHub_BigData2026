"""Small fixes of the .docx that pandoc cannot do through the reference document.

- Table cells: pandoc writes them in the Compact style, which tight lists in the text use too.
  LNCS tables are smaller than the text, so cells move to the Table Text style (9 pt).

    python3 docs/article/build/finalize_docx.py docs/article/build/out/article.docx
"""
import re
import sys
import zipfile


def fix_tables(xml):
    def cells(m):
        return m.group(0).replace('<w:pStyle w:val="Compact" />', '<w:pStyle w:val="TableText" />') \
                         .replace('<w:pStyle w:val="Compact"/>', '<w:pStyle w:val="TableText"/>')
    return re.sub(r"<w:tbl>.*?</w:tbl>", cells, xml, flags=re.S)


def fix_references(xml):
    """The numbered list after the heading 'Список литературы' -> LNCS referenceitem, numbered by its style."""
    start = xml.find("Список литературы")
    if start < 0:
        return xml
    head, tail = xml[:start], xml[start:]
    tail = re.sub(r"<w:numPr>.*?</w:numPr>", "", tail, flags=re.S)
    tail = tail.replace('<w:pStyle w:val="Compact" />', '<w:pStyle w:val="referenceitem" />') \
               .replace('<w:pStyle w:val="Compact"/>', '<w:pStyle w:val="referenceitem"/>')
    return head + tail


def main(path):
    with zipfile.ZipFile(path) as src:
        items = {name: src.read(name) for name in src.namelist()}
    document = items["word/document.xml"].decode("utf-8")
    items["word/document.xml"] = fix_references(fix_tables(document)).encode("utf-8")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as dst:
        for name, data in items.items():
            dst.writestr(name, data)


if __name__ == "__main__":
    main(sys.argv[1])
