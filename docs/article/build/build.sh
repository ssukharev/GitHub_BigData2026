#!/usr/bin/env bash
# Build the article: section files -> docs/article/article.md -> docs/article/build/out/article.docx
# in the Springer LNCS template. Needs python3 and pandoc 3.
#   docs/article/build/build.sh
# The PDF is saved from Word (File -> Save As -> PDF); there is no LaTeX in this pipeline.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build/out
python3 build/make_reference.py build/springer-lncs-template.docx build/out/lncs-reference.docx
python3 build/assemble.py
pandoc article.md -f markdown -t docx --reference-doc build/out/lncs-reference.docx \
  --resource-path=. -o build/out/article.docx
python3 build/finalize_docx.py build/out/article.docx
echo "built docs/article/build/out/article.docx" >&2
