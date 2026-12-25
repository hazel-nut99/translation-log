#!/usr/bin/env python3
"""번역 로그 마크다운 파일의 HTML 태그 및 밑줄/각주 형식을 검사하는 린터."""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ALLOWED_TAGS = {"ruby", "rt", "ins", "details", "summary"}
EXCLUDED_FILES = {"README.md", "AGENTS.md"}

TAG_TOKEN_RE = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9]*)\b([^>]*)>")
BROKEN_TAG_RE = re.compile(r"<(?:/?[a-zA-Z][a-zA-Z0-9]*)(?:[^>]*)$")
FOOTNOTE_DEF_RE = re.compile(r"^\[\^([^\]]+)\]:(.*)$")
FOOTNOTE_REF_RE = re.compile(r"\[\^([^\]]+)\](?!:)")
INS_CLOSE_REF_RE = re.compile(r"</ins>(?:\[\^([^\]]+)\])?")


@dataclass
class Issue:
    path: Path
    line: int
    message: str

    def format(self) -> str:
        return f"{self.path}:{self.line}: {self.message}"


def collect_files(targets: list[str]) -> list[Path]:
    if not targets:
        root = Path(".")
        return sorted(
            p
            for p in root.rglob("*.md")
            if p.name not in EXCLUDED_FILES and not any(part.startswith(".") for part in p.parts)
        )

    files: list[Path] = []
    for raw in targets:
        p = Path(raw)
        if p.is_dir():
            files.extend(
                sorted(
                    f
                    for f in p.rglob("*.md")
                    if f.name not in EXCLUDED_FILES
                    and not any(part.startswith(".") for part in f.parts)
                )
            )
        elif p.is_file():
            files.append(p)
        else:
            print(f"오류: 경로를 찾을 수 없습니다: {raw}", file=sys.stderr)
            sys.exit(2)
    return files


def lint_file(path: Path) -> list[Issue]:
    issues: list[Issue] = []
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()

    # Stack entries: (tag_name, start_line, has_expected_child, text_len_inside)
    stack: list[dict[str, object]] = []
    in_code_block = False

    refs: list[tuple[str, int]] = []
    defs: dict[str, int] = {}

    for lineno, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code_block = not in_code_block
            continue
        if in_code_block:
            continue

        # 1. Footnote definitions
        def_match = FOOTNOTE_DEF_RE.match(line)
        if def_match:
            fid, body = def_match.group(1), def_match.group(2).strip()
            if fid in defs:
                issues.append(
                    Issue(path, lineno, f"각주 [^{fid}]가 중복 정의되었습니다 (이전 정의: {defs[fid]}행).")
                )
            else:
                defs[fid] = lineno
            if not body:
                issues.append(Issue(path, lineno, f"각주 [^{fid}]의 내용이 비어 있습니다."))
            continue

        # 2. Check for unclosed angle-bracket tag at end of line
        if BROKEN_TAG_RE.search(line):
            issues.append(Issue(path, lineno, "닫히지 않은 HTML 태그가 있습니다 ('>' 누락)."))

        # 3. HTML tag stack validation
        pos = 0
        for m in TAG_TOKEN_RE.finditer(line):
            between = line[pos : m.start()]
            if stack and between.strip():
                stack[-1]["has_text"] = True
            pos = m.end()

            is_close = m.group(1) == "/"
            tag = m.group(2)
            attrs = m.group(3).strip()

            if tag not in ALLOWED_TAGS:
                issues.append(Issue(path, lineno, f"허용되지 않은 태그입니다: <{'/' if is_close else ''}{tag}>"))
                continue

            if is_close and attrs:
                issues.append(Issue(path, lineno, f"닫는 태그에 불필요한 내용이 있습니다: {m.group(0)}"))

            if not is_close:
                if tag == "rt":
                    if not stack or stack[-1]["tag"] != "ruby":
                        issues.append(Issue(path, lineno, "<rt> 태그는 <ruby> 안에서만 사용할 수 있습니다."))
                    else:
                        stack[-1]["has_child"] = True
                elif tag == "summary":
                    if not stack or stack[-1]["tag"] != "details":
                        issues.append(Issue(path, lineno, "<summary> 태그는 <details> 안에서만 사용할 수 있습니다."))
                    else:
                        stack[-1]["has_child"] = True
                elif tag == "ins":
                    if any(item["tag"] == "ins" for item in stack):
                        issues.append(Issue(path, lineno, "<ins> 태그는 중첩할 수 없습니다."))

                stack.append({"tag": tag, "line": lineno, "has_child": False, "has_text": False})
            else:
                if not stack:
                    issues.append(Issue(path, lineno, f"여는 태그 없이 닫는 태그 </{tag}>가 나왔습니다."))
                    continue

                top = stack[-1]
                if top["tag"] != tag:
                    issues.append(
                        Issue(
                            path,
                            lineno,
                            f"태그 짝이 맞지 않습니다: <{top['tag']}>({top['line']}행)이 닫히기 전에 </{tag}>가 나왔습니다.",
                        )
                    )
                    # Try to recover if matching tag exists deeper in stack
                    match_idx = next(
                        (i for i in range(len(stack) - 1, -1, -1) if stack[i]["tag"] == tag),
                        None,
                    )
                    if match_idx is not None:
                        stack = stack[:match_idx]
                    continue

                closed = stack.pop()
                if tag == "ruby" and not closed["has_child"]:
                    issues.append(Issue(path, int(closed["line"]), "<ruby> 안에 <rt> 태그가 없습니다."))
                elif tag == "details" and not closed["has_child"]:
                    issues.append(Issue(path, int(closed["line"]), "<details> 안에 <summary> 태그가 없습니다."))
                elif tag == "rt" and not closed["has_text"]:
                    issues.append(Issue(path, int(closed["line"]), "<rt> 태그 내용이 비어 있습니다."))
                elif tag == "ins" and not closed["has_text"] and not closed["has_child"]:
                    issues.append(Issue(path, int(closed["line"]), "<ins> 태그 내용이 비어 있습니다."))
                if stack:
                    # Propagate child presence so <ins><ruby>...</ruby></ins> counts as non-empty
                    stack[-1]["has_text"] = True

        trailing = line[pos:]
        if stack and trailing.strip():
            stack[-1]["has_text"] = True

        # 4. Check </ins> is immediately followed by [^N]
        for m in INS_CLOSE_REF_RE.finditer(line):
            if m.group(1) is None:
                issues.append(Issue(path, lineno, "</ins> 뒤에 각주 참조([^번호])가 없습니다."))

        # 5. Check every [^N] reference is immediately preceded by </ins>
        for m in FOOTNOTE_REF_RE.finditer(line):
            fid = m.group(1)
            refs.append((fid, lineno))
            before = line[: m.start()]
            if not before.endswith("</ins>"):
                issues.append(Issue(path, lineno, f"각주 [^{fid}] 앞에 밑줄(</ins>)이 없습니다."))

    # Unclosed tags at EOF
    for item in stack:
        issues.append(Issue(path, int(item["line"]), f"<{item['tag']}> 태그가 닫히지 않았습니다."))

    # 6. Footnote reference <-> definition matching & numbering
    seen_refs: dict[str, int] = {}
    for fid, lineno in refs:
        if fid in seen_refs:
            issues.append(
                Issue(path, lineno, f"각주 [^{fid}]가 중복 참조되었습니다 (이전 참조: {seen_refs[fid]}행).")
            )
        else:
            seen_refs[fid] = lineno
        if fid not in defs:
            issues.append(Issue(path, lineno, f"각주 [^{fid}]의 정의가 파일에 없습니다."))

    for fid, lineno in defs.items():
        if fid not in seen_refs:
            issues.append(Issue(path, lineno, f"각주 [^{fid}]가 본문에서 사용되지 않았습니다."))

    # Sequential numbering check (1, 2, ..., N)
    if refs:
        expected = 1
        for fid, lineno in refs:
            if not fid.isdigit() or int(fid) != expected:
                issues.append(
                    Issue(path, lineno, f"각주 번호 순서가 맞지 않습니다: [^{expected}] 예상, [^{fid}] 발견.")
                )
                break
            expected += 1

    return issues


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="번역 로그 마크다운 린터")
    parser.add_argument("paths", nargs="*", help="검사할 파일 또는 디렉터리 (생략 시 전체 .md 파일 검사)")
    args = parser.parse_args(argv)

    files = collect_files(args.paths)
    if not files:
        print("검사할 마크다운 파일이 없습니다.")
        return 0

    all_issues: list[Issue] = []
    for f in files:
        all_issues.extend(lint_file(f))

    if all_issues:
        for issue in all_issues:
            print(issue.format())
        print(f"\n총 {len(all_issues)}개의 문제가 발견되었습니다 ({len(files)}개 파일 검사).")
        return 1

    print(f"OK: {len(files)}개 파일에서 문제가 발견되지 않았습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
