"""Release checks for the shared desktop and mobile UI catalogs."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re

from aix.error_codes import DETAIL_CODES, STATUS_CODES

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "AIX-UI-SVG-Sources" / "app"


VISIBLE = r"""() => {
    const nodes = [...document.querySelectorAll('body *:not(svg *)')].filter(el =>
        !el.closest('svg, [data-language], [hidden], script, style') &&
        (el.getClientRects().length || el.closest('select')?.getClientRects().length));
    return [document.title, ...nodes.flatMap(el => [
        ...[...el.childNodes].filter(n => n.nodeType === 3).map(n => n.nodeValue),
        ...['title','aria-label','placeholder','alt','data-subtitle'].map(a => el.getAttribute(a))
    ])].filter(Boolean).join('\n');
}"""


def check_labels(page, allowed=()):
    labels = page.evaluate(VISIBLE)
    assert not re.search("[\ue000\ue001]", labels), "An unresolved message was displayed"
    for content in allowed:
        labels = labels.replace(content, "")
    remaining = re.findall(r"[一-鿿]+", labels)
    assert not remaining, (page.url.split("#")[-1], remaining)


def unique(pairs):
    result = {}
    for key, value in pairs:
        assert key not in result, f"Duplicate translation: {key}"
        assert re.fullmatch(r"[a-z0-9_]+(?:\.[a-z0-9_]+)+", key), key
        assert isinstance(value, str) and value.strip(), key
        result[key] = value
    return result


def catalog(lang):
    return json.loads((UI / f"{lang}.json").read_text(encoding="utf-8"), object_pairs_hook=unique)


def check_coverage(directory):
    inventory = (ROOT / "docs/AIX-双语页面清单.md").read_text(encoding="utf-8")
    pages = re.findall(r"^\| ([A-Z]\d{2}) \|", inventory, flags=re.MULTILINE)
    assert pages and len(set(pages)) == len(pages), "Missing or duplicate page IDs"
    coverage = json.loads((directory / "coverage.json").read_text(encoding="utf-8"))
    assert set(pages) == coverage.keys(), set(pages) ^ coverage.keys()
    for key, page in coverage.items():
        assert page["checks"] and page["automated"] == "pass", key
        for entry in ("desktop", "mobile"):
            assert page[entry], (key, entry)
            for filename in page[entry]:
                path = (directory / filename).resolve()
                assert path.is_relative_to(directory.resolve()) and path.is_file(), path
                with path.open("rb") as image:
                    assert image.read(8) == b"\x89PNG\r\n\x1a\n", path
    print(f"PASS {len(pages)} inventory entries with desktop and mobile evidence")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, help="Check release coverage against the page inventory")
    args = parser.parse_args()
    zh, en = catalog("zh-CN"), catalog("en")
    assert zh.keys() == en.keys(), zh.keys() ^ en.keys()
    for key, label in en.items():
        assert not re.search(r"[\u3400-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]", label), (key, label)
        tokens = r"\{[a-zA-Z_][a-zA-Z_0-9]*\}"
        assert sorted(re.findall(tokens, label)) == sorted(re.findall(tokens, zh[key])), key
        for text in (label, zh[key]):
            assert not re.search(r"[{}]", re.sub(tokens, "", text)), key
    scripts = "\n".join(p.read_text(encoding="utf-8") for p in UI.glob("*.js"))
    direct = set(re.findall(r"""\b(?:msg|t)\(["']([a-z][\w.]*\w)["']""", scripts))
    trust = set(re.findall(r'metric\("(\w+)"', (ROOT / "aix/services/metrics.py").read_text(encoding="utf-8")))
    required = direct | set(DETAIL_CODES.values()) | set(STATUS_CODES.values())
    required.update(f"trust.{kind}.{metric}" for metric in trust for kind in ("definition", "metric"))
    assert not required - en.keys(), required - en.keys()
    for key in en:
        assert key in scripts or key.removesuffix(".single") in required, f"Unused translation: {key}"
    for labels in (zh, en):
        assert labels["order.status.pending_payment"] != labels["payment.status.pending_verification"]
    # Language self-names and the bundle failure message must work before a dictionary is available.
    for line in scripts.splitlines():
        if re.search(r"[\u3400-\u9fff]", line):
            assert "简体中文" in line or "语言加载失败，请重试" in line, line
    print(f"PASS {len(en)} bilingual messages, placeholders, error codes and {len(trust)} metric definitions")
    if args.evidence_dir:
        check_coverage(args.evidence_dir)


if __name__ == "__main__":
    main()
