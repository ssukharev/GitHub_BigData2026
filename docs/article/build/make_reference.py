"""Make the pandoc reference document from the Springer LNCS Word template.

pandoc writes paragraphs with its own style names (Body Text, First Paragraph, Image Caption and so on).
The LNCS template has other names (p1a, figurecaption, tablecaption), so this script adds the pandoc
names to the template's styles, each based on the matching LNCS style. Page size, margins, fonts and the
LNCS styles themselves stay as they are in the template.

    python3 docs/article/build/make_reference.py docs/article/build/springer-lncs-template.docx \
        docs/article/build/lncs-reference.docx
"""
import sys
import zipfile

# pandoc style name -> (style id, LNCS style it is based on, extra paragraph and run properties)
PARAGRAPH_STYLES = [
    ("Body Text", "BodyText", "Normal", "", ""),
    ("First Paragraph", "FirstParagraph", "p1a", "", ""),
    ("Compact", "Compact", "Normal",
     '<w:spacing w:before="0" w:after="0" w:line="240" w:lineRule="atLeast"/><w:ind w:firstLine="0"/>'
     '<w:jc w:val="left"/>', ""),
    ("Block Text", "BlockText", "Normal", '<w:ind w:left="567" w:right="567" w:firstLine="0"/>', ""),
    ("Image Caption", "ImageCaption", "figurecaption", "", ""),
    ("Table Caption", "TableCaption", "tablecaption", "", ""),
    ("Figure", "Figure", "Normal",
     '<w:keepNext/><w:spacing w:before="240" w:after="0"/><w:ind w:firstLine="0"/><w:jc w:val="center"/>', ""),
    ("Captioned Figure", "CaptionedFigure", "Normal",
     '<w:keepNext/><w:spacing w:before="240" w:after="0"/><w:ind w:firstLine="0"/><w:jc w:val="center"/>', ""),
    ("Bibliography", "Bibliography", "referenceitem", "", ""),
    # table cells: finalize_docx.py moves them from Compact to this style
    ("Table Text", "TableText", "Normal",
     '<w:spacing w:before="0" w:after="0" w:line="220" w:lineRule="atLeast"/><w:ind w:firstLine="0"/>'
     '<w:jc w:val="left"/>', '<w:sz w:val="18"/><w:szCs w:val="18"/>'),
]

TABLE_STYLE = """<w:style w:type="table" w:styleId="Table"><w:name w:val="Table"/><w:basedOn w:val="TableNormal"/>
<w:uiPriority w:val="59"/><w:pPr><w:spacing w:before="0" w:after="0" w:line="220" w:lineRule="atLeast"/>
<w:ind w:firstLine="0"/><w:jc w:val="left"/></w:pPr><w:rPr><w:sz w:val="17"/><w:szCs w:val="17"/></w:rPr>
<w:tblPr><w:tblBorders><w:top w:val="single" w:sz="8" w:space="0" w:color="000000"/>
<w:bottom w:val="single" w:sz="8" w:space="0" w:color="000000"/></w:tblBorders>
<w:tblCellMar><w:left w:w="57" w:type="dxa"/><w:right w:w="57" w:type="dxa"/></w:tblCellMar></w:tblPr>
<w:tblStylePr w:type="firstRow"><w:rPr><w:b/></w:rPr><w:tblPr/><w:tcPr><w:tcBorders>
<w:bottom w:val="single" w:sz="4" w:space="0" w:color="000000"/></w:tcBorders></w:tcPr></w:tblStylePr></w:style>"""


def paragraph_style(name, style_id, based_on, ppr, rpr):
    return (f'<w:style w:type="paragraph" w:customStyle="1" w:styleId="{style_id}"><w:name w:val="{name}"/>'
            f'<w:basedOn w:val="{based_on}"/><w:qFormat/>'
            + (f"<w:pPr>{ppr}</w:pPr>" if ppr else "")
            + (f"<w:rPr>{rpr}</w:rPr>" if rpr else "")
            + "</w:style>")


def main(template, output):
    with zipfile.ZipFile(template) as src:
        items = {name: src.read(name) for name in src.namelist()}
    styles = items["word/styles.xml"].decode("utf-8")
    added = "".join(paragraph_style(*s) for s in PARAGRAPH_STYLES if f'w:styleId="{s[1]}"' not in styles)
    if 'w:styleId="Table"' not in styles:
        added += TABLE_STYLE
    items["word/styles.xml"] = styles.replace("</w:styles>", added + "</w:styles>").encode("utf-8")
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as dst:
        for name, data in items.items():
            dst.writestr(name, data)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
