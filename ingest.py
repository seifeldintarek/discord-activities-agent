import html
import re
from pathlib import Path

import chromadb
from langchain_text_splitters import RecursiveCharacterTextSplitter

from retriever import COLLECTION, DB_PATH, ROOT, embed_passages

DOCS_ROOT = ROOT / "discord-api-docs"
DOCS_URL = "https://discord.com/developers/docs/"
CHUNK_SIZE = 1200
CHUNK_OVERLAP = 150
MAX_CODE_CHUNK = 2400

COMPONENTS = (
    "CardGroup|Card|Info|Warning|Tip|Note|Check|Danger|Callout|AccordionGroup|Accordion|"
    "Steps|Step|Tabs|Tab|CodeGroup|Frame|Expandable|ManualAnchor|LinkButton|YouTubeEmbed"
)
CALLOUTS = {"Info": "Info", "Warning": "Warning", "Tip": "Tip", "Note": "Note", "Check": "Check", "Danger": "Danger"}

FENCE_RE = re.compile(r"^(\s*)(`{3,}|~{3,})")
HEADER_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*#*$")
FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
IMPORT_RE = re.compile(r"^\s*(import|export)\s.*$", re.M)
ICON_PROP_RE = re.compile(r"\s+icon=\{<[^}]*?/>\}")
YOUTUBE_RE = re.compile(r"<YouTubeEmbed\b(.*?)/>", re.S)
LINKBUTTON_RE = re.compile(r'<LinkButton\b[^>]*?\bto="([^"]+)"[^>]*>(.*?)</LinkButton>', re.S)
OPEN_TAG_RE = re.compile(rf"<({COMPONENTS})\b([^>]*?)/?>", re.S)
CLOSE_TAG_RE = re.compile(rf"</({COMPONENTS})>")
ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
LINK_RE = re.compile(r"(?<!!)\[([^\]]+)\]\(([^)\s]+)\)")
RULE_RE = re.compile(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$", re.M)


def find_files() -> list[Path]:
    activities = sorted((DOCS_ROOT / "developers" / "activities").rglob("*.mdx"))
    tutorials = sorted((DOCS_ROOT / "developers" / "tutorials").glob("*.mdx"))
    return activities + tutorials


def page_url(path: Path) -> str:
    rel = path.relative_to(DOCS_ROOT / "developers").with_suffix("")
    return DOCS_URL + rel.as_posix()


def parse_frontmatter(text: str) -> tuple[dict, str]:
    match = FRONTMATTER_RE.match(text)
    if not match:
        return {}, text
    meta = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip()] = value.strip().strip("'\"")
    return meta, text[match.end():]


def absolutize(target: str, url: str) -> str | None:
    if target.startswith(("http://", "https://", "mailto:")):
        return target
    if target.startswith("#"):
        return url + target
    if target.startswith("/developers/"):
        return DOCS_URL + target[len("/developers/"):]
    return None


def replace_link(match: re.Match, url: str) -> str:
    text, target = match.group(1), match.group(2)
    absolute = absolutize(target, url)
    return f"[{text}]({absolute})" if absolute else text


def replace_open_tag(match: re.Match, url: str) -> str:
    name, attrs = match.group(1), dict(ATTR_RE.findall(match.group(2)))
    if name in CALLOUTS:
        return f"**{CALLOUTS[name]}:** "
    parts = []
    if attrs.get("title"):
        parts.append(f"**{attrs['title']}**")
    if attrs.get("href"):
        link = absolutize(attrs["href"], url)
        if link:
            parts.append(f"({link})")
    if attrs.get("description"):
        parts.append(f"- {attrs['description']}")
    return "\n" + " ".join(parts) + "\n" if parts else ""


def clean_prose(text: str, url: str) -> str:
    text = IMPORT_RE.sub("", text)
    text = ICON_PROP_RE.sub("", text)
    text = YOUTUBE_RE.sub(lambda m: f"[video: {dict(ATTR_RE.findall(m.group(1))).get('title', 'YouTube video')}]", text)
    text = LINKBUTTON_RE.sub(lambda m: f"[{m.group(2).strip()}]({m.group(1)})", text)
    text = OPEN_TAG_RE.sub(lambda m: replace_open_tag(m, url), text)
    text = CLOSE_TAG_RE.sub("", text)
    text = IMAGE_RE.sub(lambda m: f"[image: {m.group(1).strip() or 'diagram'}]", text)
    text = LINK_RE.sub(lambda m: replace_link(m, url), text)
    text = RULE_RE.sub("", text)
    text = html.unescape(text)
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(lines)


def split_code_and_prose(text: str) -> list[tuple[str, str]]:
    segments, buffer, fence, indent = [], [], None, 0
    for line in text.splitlines():
        match = FENCE_RE.match(line)
        if fence is None and match:
            segments.append(("prose", "\n".join(buffer)))
            buffer, fence, indent = [line.strip()], match.group(2), len(match.group(1))
        elif fence is not None:
            buffer.append(line[indent:] if line[:indent].strip() == "" else line.strip())
            if line.strip() == fence:
                segments.append(("code", "\n".join(buffer)))
                buffer, fence = [], None
        else:
            buffer.append(line)
    segments.append(("code" if fence else "prose", "\n".join(buffer)))
    return segments


def clean_document(body: str, url: str) -> str:
    parts = []
    for kind, text in split_code_and_prose(body):
        parts.append(text if kind == "code" else clean_prose(text, url))
    cleaned = "\n\n".join(parts)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def split_by_headers(text: str) -> list[tuple[list[str], str]]:
    sections, path, buffer, in_code = [], [], [], False
    for line in text.splitlines():
        if FENCE_RE.match(line):
            in_code = not in_code
        header = None if in_code else HEADER_RE.match(line)
        if header:
            sections.append((list(path), "\n".join(buffer).strip()))
            level = len(header.group(1))
            path = path[: level - 1] + [""] * max(0, level - 1 - len(path)) + [header.group(2)]
            buffer = []
        else:
            buffer.append(line)
    sections.append((list(path), "\n".join(buffer).strip()))
    return [([p for p in hp if p], body) for hp, body in sections if body]


def split_units(section: str) -> list[str]:
    units = []
    for kind, text in split_code_and_prose(section):
        if kind == "code":
            units.append(text.strip())
        else:
            units.extend(p.strip() for p in re.split(r"\n\s*\n", text) if p.strip())
    return units


prose_splitter = RecursiveCharacterTextSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP)
code_splitter = RecursiveCharacterTextSplitter(
    chunk_size=MAX_CODE_CHUNK, chunk_overlap=CHUNK_OVERLAP, separators=["\n\n", "\n", " ", ""]
)


def chunk_section(section: str) -> list[str]:
    units = []
    for unit in split_units(section):
        is_code = unit.startswith(("```", "~~~"))
        if is_code and len(unit) > MAX_CODE_CHUNK:
            units.extend(code_splitter.split_text(unit))
        elif not is_code and len(unit) > CHUNK_SIZE:
            units.extend(prose_splitter.split_text(unit))
        else:
            units.append(unit)

    chunks, current = [], []
    for unit in units:
        if current and len("\n\n".join(current + [unit])) > CHUNK_SIZE:
            chunks.append("\n\n".join(current))
            tail = current[-1]
            current = [tail] if len(tail) <= CHUNK_OVERLAP and not tail.startswith("```") else []
        current.append(unit)
    if current:
        chunks.append("\n\n".join(current))
    return chunks


def build_chunks(path: Path) -> list[dict]:
    meta, body = parse_frontmatter(path.read_text(encoding="utf-8"))
    url = page_url(path)
    title = meta.get("title", path.stem)
    category = "activities" if "activities" in path.parts else "tutorials"
    source = path.relative_to(DOCS_ROOT).as_posix()

    chunks = []
    for header_path, section in split_by_headers(clean_document(body, url)):
        if header_path and header_path[0] == title:
            header_path = header_path[1:]
        header_text = " > ".join(header_path) or "Introduction"
        for piece in chunk_section(section):
            chunks.append({
                "id": f"{source}::{len(chunks)}",
                "text": f"{title}\nSection: {header_text}\n\n{piece}",
                "metadata": {
                    "source": source,
                    "title": title,
                    "description": meta.get("description", ""),
                    "header_path": header_text,
                    "category": category,
                    "url": url,
                },
            })
    return chunks


def main():
    files = find_files()
    chunks = [chunk for path in files for chunk in build_chunks(path)]

    client = chromadb.PersistentClient(path=str(DB_PATH))
    if COLLECTION in [c.name for c in client.list_collections()]:
        client.delete_collection(COLLECTION)
    collection = client.create_collection(COLLECTION, metadata={"hnsw:space": "cosine"})

    texts = [c["text"] for c in chunks]
    collection.add(
        ids=[c["id"] for c in chunks],
        documents=texts,
        metadatas=[c["metadata"] for c in chunks],
        embeddings=embed_passages(texts),
    )

    lengths = [len(t) for t in texts]
    by_category = {cat: sum(c["metadata"]["category"] == cat for c in chunks) for cat in ("activities", "tutorials")}
    print(f"Files indexed:        {len(files)}")
    print(f"Chunks:               {len(chunks)} {by_category}")
    print(f"Average chunk length: {sum(lengths) / len(lengths):.0f} chars (min {min(lengths)}, max {max(lengths)})")
    print(f"Distance metric:      {collection.metadata.get('hnsw:space')}")
    print(f"Stored in:            {DB_PATH}")


if __name__ == "__main__":
    main()
