"""Assemble docs/article/article.md from the section files.

Each author keeps writing their own section file. This script puts them in the order of the article and
makes the numbering global:

- sections get LNCS numbers ("1 Введение", "1.1 ..."); third-level headings become run-in headings;
- figures and tables are numbered through the whole article, captions and references in the text follow;
- the reference lists of all sections are merged into one list (references.txt), numbered by the first
  citation, and every [n] in the text is rewritten to the global number;
- relative links to the repository become GitHub links, so they work in the .docx too.

    python3 docs/article/build/assemble.py        # writes docs/article/article.md, prints warnings

Do not edit article.md by hand: edit the sections and run build.sh again.
"""
import os
import re
import sys

ARTICLE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # docs/article
REPO_URL = "https://github.com/ssukharev/GitHub_BigData2026/blob/main/"

# (file, section number, local prefix of its numbered subsections, demote headings by one level,
#  citation namespace, title used when the file is missing)
PARTS = [
    ("introduction.md", 1, "1", False, "stas", None),
    ("data_sources.md", 2, "2", False, "stas", None),
    ("architecture.md", 3, "3", False, "stas", None),
    ("task1_ai_impact.md", 4, "1", False, "task1", None),
    ("task1_repo_cohorts.md", 4, "1", True, "task1", None),
    ("task2_seasonality.md", 5, "2", False, "task2", "Задача 2. Сезонность активности на GitHub (#80)"),
    ("task3_developers_per_capita.md", 6, "3", False, "task3", None),
    ("task4_popularity.md", 7, "4", False, "task4", "Задача 4. Прогноз популярности репозиториев (#81)"),
    ("task5_classification.md", 8, "5", False, "task5", "Задача 5. Классификация репозиториев по типу (#79)"),
    ("limitations.md", 9, "9", False, "stas", None),
    ("conclusion.md", 10, "10", False, "stas", "Заключение"),
]

warnings = []


def warn(message):
    warnings.append(message)


# ---------- references ----------

def load_references(path):
    """references.txt: entries separated by blank lines; first line 'match: a | b', the rest is the text."""
    entries = []
    with open(path, encoding="utf-8") as f:
        blocks = re.split(r"\n\s*\n", f.read().strip())
    for block in blocks:
        lines = [line for line in block.splitlines() if not line.startswith("#")]
        if not lines:
            continue
        if not lines[0].startswith("match:"):
            raise SystemExit("references.txt: an entry must start with 'match:': " + lines[0])
        tokens = [t.strip() for t in lines[0][len("match:"):].split("|") if t.strip()]
        entries.append({"tokens": tokens, "text": " ".join(line.strip() for line in lines[1:])})
    return entries


def match_reference(text, entries):
    found = [i for i, e in enumerate(entries) if any(t in text for t in e["tokens"])]
    return found


# ---------- reading sections ----------

def split_sources(text):
    """Cut the '## Источники' part off a section and return (body, {local number: text})."""
    m = re.search(r"^#{1,3}\s+(Источники|Литература|Список литературы)\s*$", text, re.M)
    if not m:
        return text, {}
    body, tail = text[:m.start()], text[m.end():]
    nxt = re.search(r"^#{1,2}\s+\S", tail, re.M)
    sources, rest = (tail[:nxt.start()], tail[nxt.start():]) if nxt else (tail, "")
    local = {}
    for line in sources.splitlines():
        lm = re.match(r"^\s*(\d+)\.\s+(.*)", line)
        if lm:
            local[int(lm.group(1))] = lm.group(2)
    return body + rest, local


def drop_draft_note(text):
    return re.sub(r"\A(#[^\n]*\n+)\*Черновик[^\n]*\n+", r"\1", text)


def strip_number(title):
    return re.sub(r"^\s*\d+(\.\d+)*\.?\s+", "", title).strip()


def blocks_of(text):
    return [b for b in re.split(r"\n\s*\n", text.strip("\n")) if b.strip()]


def is_plain_paragraph(block):
    """A paragraph a run-in heading can be glued to: not a table, figure, list, caption or bold lead."""
    return not re.match(r"^(\||!\[|#|\*|_|\s*[-+]\s|\s*\d+\.\s|Table:|:::|```)", block)


# ---------- the assembly ----------

def main():
    references = load_references(os.path.join(ARTICLE, "build", "references.txt"))
    sections = []          # (number, title, blocks, namespace, local prefix)
    local_refs = {}        # namespace -> {local number: [entry indexes]}
    seen_files = set()

    for name, number, prefix, demote, ns, missing_title in PARTS:
        path = os.path.join(ARTICLE, name)
        if not os.path.exists(path):
            sections.append((number, missing_title, ["*Раздел готовится.*"], ns, prefix, False))
            warn(f"{name}: no file yet, a placeholder is in the article")
            continue
        seen_files.add(name)
        with open(path, encoding="utf-8") as f:
            text = drop_draft_note(f.read())
        text, local = split_sources(text)
        refs = local_refs.setdefault(ns, {})
        for n, ref_text in local.items():
            found = match_reference(ref_text, references)
            if not found:
                warn(f"{name}: reference {n} is not in references.txt: {ref_text[:90]}")
            refs[n] = found
        sections.append((number, None, blocks_of(text), ns, prefix, demote))

    # headings, run-in headings, cross references to subsections
    body = []
    sub_counter = {}
    title_done = set()
    for number, missing_title, blocks, ns, prefix, demote in sections:
        if missing_title is not None:
            body.append(f"# {number} {missing_title}")
            body.extend(blocks)
            continue
        i = 0
        while i < len(blocks):
            block = blocks[i]
            hm = re.match(r"^(#{1,6})\s+(.*)$", block)
            if hm and "\n" not in block.strip():
                level = len(hm.group(1)) + (1 if demote else 0)
                title = strip_number(hm.group(2))
                if level == 1:
                    if number in title_done:
                        warn(f"section {number}: a second level-1 heading '{title}' was kept as level 2")
                        level = 2
                    else:
                        title_done.add(number)
                        body.append(f"# {number} {title}")
                        i += 1
                        continue
                if level == 2:
                    sub_counter[number] = sub_counter.get(number, 0) + 1
                    body.append(f"## {number}.{sub_counter[number]} {title}")
                    i += 1
                    continue
                # level 3 and deeper: LNCS run-in heading
                run_in = f"**{title.rstrip('.')}.**"
                if i + 1 < len(blocks) and is_plain_paragraph(blocks[i + 1]):
                    blocks[i + 1] = run_in + " " + blocks[i + 1]
                else:
                    body.append(run_in)
                i += 1
                continue
            # "(1.8)" -> "(4.8)": references to the section's own subsections
            if prefix != str(number):
                block = re.sub(r"\(" + re.escape(prefix) + r"\.(\d+)\)", lambda m: f"({number}.{m.group(1)})", block)
            body.append((ns, block))
            i += 1

    body = [b if isinstance(b, tuple) else (None, b) for b in body]

    # figures and tables: global numbers in the order of the article
    figure_no, table_no = {}, {}
    out = []
    fig_count = tab_count = 0
    k = 0
    pending_table_caption = None
    while k < len(body):
        ns, block = body[k]
        im = re.match(r"^!\[(.*?)\]\(([^)]+)\)(\{[^}]*\})?\s*$", block.strip(), re.S)
        if im:
            caption, label = im.group(1), None
            if k + 1 < len(body):
                cm = re.match(r"^\*(.+)\*$", body[k + 1][1].strip(), re.S)
                if cm and not cm.group(1).startswith("*"):
                    caption = cm.group(1).strip()
                    body.pop(k + 1)
            lm = re.match(r"^(?:Рисунок|Рис\.)\s*(\d+(?:\.\d+)?)\.?\s*(.*)$", caption, re.S)
            if lm:
                label, caption = lm.group(1), lm.group(2)
            fig_count += 1
            if label:
                figure_no[label] = fig_count
            target = im.group(2)
            prefix = f"![Рис. {fig_count}. "
            out.append((ns, prefix + f"{caption.strip()}]({target}){{width=100%}}", len(prefix)))
            k += 1
            continue
        tm = re.match(r"^(\*\*|\*)(?:Таблица|Табл\.)\s*(\d+(?:\.\d+)?)\.?\s*(.*?)\1$", block.strip(), re.S)
        if tm:
            tab_count += 1
            table_no[tm.group(2)] = tab_count
            pending_table_caption = f"Table: Таблица {tab_count}. {tm.group(3).strip()}"
            k += 1
            continue
        if block.lstrip().startswith("|"):
            if pending_table_caption:
                out.append((ns, pending_table_caption, len(pending_table_caption.split(". ", 1)[0]) + 2))
                pending_table_caption = None
            else:
                warn("a table without a caption: " + block.strip().splitlines()[0][:80])
        out.append((ns, block, 0))
        k += 1
    if pending_table_caption:
        warn("a table caption without a table: " + pending_table_caption)

    def renumber_refs(text):
        text = re.sub(r"((?:[Рр]исун\w*|[Рр]ис\.)\s*)(\d+(?:\.\d+)?)(?![\d.]*\d)",
                      lambda m: m.group(1) + str(figure_no[m.group(2)]) if m.group(2) in figure_no else m.group(0),
                      text)
        text = re.sub(r"((?:[Тт]аблиц\w*|[Тт]абл\.)\s*)(\d+(?:\.\d+)?)(?![\d.]*\d)",
                      lambda m: m.group(1) + str(table_no[m.group(2)]) if m.group(2) in table_no else m.group(0),
                      text)
        return text

    # citations: [n], [n-m], [n, m], [n]-[m] -> global numbers by first citation
    order = []

    def global_numbers(ns, locals_):
        result = []
        for n in locals_:
            found = local_refs.get(ns, {}).get(n)
            if found is None:
                warn(f"citation [{n}] in namespace {ns} has no reference")
                continue
            for idx in found:
                if idx not in order:
                    order.append(idx)
                result.append(order.index(idx) + 1)
        return sorted(set(result))

    def format_numbers(numbers):
        parts, start = [], None
        for j, n in enumerate(numbers):
            if start is None:
                start = n
            if j + 1 == len(numbers) or numbers[j + 1] != n + 1:
                parts.append(str(start) if start == n else (f"{start}, {n}" if n == start + 1 else f"{start}–{n}"))
                start = None
        return "[" + ", ".join(parts) + "]"

    def expand(spec):
        nums = []
        for part in re.split(r"\s*,\s*", spec):
            rm = re.match(r"^(\d+)\s*[-–]\s*(\d+)$", part)
            if rm:
                nums.extend(range(int(rm.group(1)), int(rm.group(2)) + 1))
            elif part.isdigit():
                nums.append(int(part))
        return nums

    def rewrite_citations(ns, text):
        if ns is None or re.match(r"^\[[^\]]+\]:\s", text):  # link definitions stay as they are
            return text
        text = re.sub(r"\[(\d+)\]\s*[-–]\s*\[(\d+)\]", r"[\1-\2]", text)
        return re.sub(r"\[(\d+(?:\s*[-–,]\s*\d+)*)\](?![(\[])",
                      lambda m: format_numbers(global_numbers(ns, expand(m.group(1)))), text)

    def absolute_links(text):
        def fix(m):
            target = m.group(2)
            if re.match(r"^(https?:|#|mailto:)", target) or m.group(0).startswith("!"):
                return m.group(0)
            path = os.path.normpath(os.path.join("docs/article", target.split("#")[0]))
            anchor = "#" + target.split("#", 1)[1] if "#" in target else ""
            return f"{m.group(1)}({REPO_URL}{path}{anchor})"
        return re.sub(r"(!?\[[^\]]*\])\(([^)\s]+)\)", fix, text)

    final = []
    for ns, block, keep in out:
        if not block.startswith("#"):
            # the generated "Рис. N." / "Таблица N." prefix of a caption is already global
            head, rest = block[:keep], block[keep:]
            block = head + absolute_links(rewrite_citations(ns, renumber_refs(rest)))
        final.append(block)

    for ns, refs in local_refs.items():
        for n, found in refs.items():
            for idx in found:
                if idx not in order:
                    warn(f"reference {n} of namespace {ns} is never cited: {references[idx]['text'][:70]}")

    with open(os.path.join(ARTICLE, "front.md"), encoding="utf-8") as f:
        front = f.read().strip()
    reference_list = "\n".join(f"{j}. {references[idx]['text']}" for j, idx in enumerate(order, 1))
    header = ("<!-- Generated by docs/article/build/assemble.py from the section files. "
              "Do not edit by hand: edit the sections and run docs/article/build/build.sh. -->")
    text = "\n\n".join([header, front] + final + [
        "# Список литературы",
        '::: {custom-style="referenceitem"}\n' + reference_list + "\n:::",
    ]) + "\n"
    with open(os.path.join(ARTICLE, "article.md"), "w", encoding="utf-8") as f:
        f.write(text)

    words = len(re.findall(r"\w+", re.sub(r"\(https?://[^)]*\)|`[^`]*`", "", "\n".join(final))))
    print(f"article.md: {len(final)} blocks, about {words} words, {fig_count} figures, {tab_count} tables, "
          f"{len(order)} references", file=sys.stderr)
    for w in warnings:
        print("WARN " + w, file=sys.stderr)


if __name__ == "__main__":
    main()
