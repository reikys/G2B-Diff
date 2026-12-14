"""두 나라장터 공고 사본을 오프라인에서 비교해 HTML로 저장합니다."""
import argparse
import csv
import difflib
import io
import json
import re
import sys
from datetime import datetime
from html import escape
from pathlib import Path

FIELDS = {
    "공고번호": ("bidNtceNo", "입찰공고번호"),
    "차수": ("bidNtceOrd", "입찰공고차수", "공고차수"),
    "공고명": ("bidNtceNm", "입찰공고명"),
    "공고종류": ("ntceKindNm", "공고종류명"),
    "공고기관": ("ntceInsttNm", "공고기관명"),
    "수요기관": ("dminsttNm", "수요기관명"),
    "추정가격": ("presmptPrce", "추정가격(원)"),
    "배정예산": ("asignBdgtAmt", "bdgtAmt", "배정예산액", "배정예산(원)", "예산액"),
    "입찰마감": ("bidClseDt", "입찰마감일시", "입찰서제출마감일시", "투찰마감일시"),
    "개찰일시": ("opengDt", "개찰"),
    "규격": ("규격서", "규격내용", "specification"),
    "참가조건": ("참가자격", "입찰참가자격", "입찰참가조건", "eligibility"),
}
ALIASES = {name: label for label, names in FIELDS.items() for name in (label, *names)}
AMOUNTS = ("추정가격", "배정예산")


def read_text(path):
    with path.open("rb") as stream:
        raw = stream.read(5_000_001)
    if len(raw) > 5_000_000 or b"\0" in raw:
        raise ValueError("5 MB 이하 UTF-8 또는 CP949 텍스트만 지원합니다.")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp949")


def unique(pairs):
    row = {}
    for key, value in pairs:
        if key in row:
            raise ValueError("중복 필드가 있습니다.")
        row[key] = value
    return row


def read_row(path):
    text = read_text(path)
    if path.suffix.lower() == ".csv":
        rows = csv.reader(io.StringIO(text, newline=""), strict=True)
        header, row = next(rows, []), next(rows, [])
        if not header or not row or next(rows, None) is not None:
            raise ValueError("CSV는 열 이름과 공고 한 건이 필요합니다.")
        if len(header) != len(row) or not all(k.strip() for k in header):
            raise ValueError("CSV 열 개수나 이름을 확인하세요.")
        return unique(zip(header, row))
    if path.suffix.lower() != ".json":
        raise ValueError(".json 또는 .csv 형식만 지원합니다.")
    data = json.loads(text, object_pairs_hook=unique)
    if isinstance(data, dict) and "response" in data:
        response = data["response"]
        if not isinstance(response, dict) or not isinstance(response.get("body"), dict):
            raise ValueError("API 응답 본문이 없습니다.")
        header = response.get("header", {})
        if not isinstance(header, dict) or str(header.get("resultCode", "00")) not in {"00", "0", "0000"}:
            raise ValueError("API 응답이 성공 상태가 아닙니다.")
        data = response["body"].get("items")
        if isinstance(data, dict) and "item" in data:
            data = data["item"]
    if isinstance(data, list) and len(data) == 1:
        data = data[0]
    if not isinstance(data, dict):
        raise ValueError("JSON 파일마다 공고 한 건만 넣어 주세요.")
    return data


def normalize(label, value):
    if value is None:
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(f"{label}은 문자열이나 숫자여야 합니다.")
    text = str(value).strip()
    if text in ("", "-"):
        return ""
    if label in AMOUNTS:
        if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.0+)? *원?", text):
            raise ValueError(f"{label}을 원 단위 정수로 입력하세요.")
        return f"{int(text.rstrip('원 ').replace(',', '').split('.')[0]):,}원"
    if label in ("입찰마감", "개찰일시"):
        for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                return datetime.strptime(text, pattern).isoformat(sep=" ")
            except ValueError:
                pass
    return text


def load(path):
    notice = {}
    for name, value in read_row(path).items():
        label = ALIASES.get("".join(name.split()))
        if not label:
            continue
        if label in notice:
            raise ValueError(f"{label} 열이 중복됩니다.")
        notice[label] = normalize(label, value)
    match = re.fullmatch(r"([a-zA-Z0-9]+)(?:-([0-9]{3}))?", notice.get("공고번호", ""))
    if not match:
        raise ValueError("공고번호가 없거나 형식이 잘못됐습니다.")
    number, suffix = match.groups()
    notice["공고번호"] = number.upper()
    order = notice.get("차수") or suffix or ""
    if order and (not re.fullmatch("[0-9]{1,3}", order) or (suffix and order.zfill(3) != suffix)):
        raise ValueError("공고번호의 차수와 차수 열을 확인하세요.")
    notice["차수"] = order.zfill(3) if order else ""
    if not any(v for k, v in notice.items() if k not in ("공고번호", "차수")):
        raise ValueError("지원하는 공고 내용이 없습니다.")
    return notice


def compare(before, after):
    if before["공고번호"] != after["공고번호"]:
        raise ValueError("서로 다른 공고번호입니다.")
    if before["차수"] and after["차수"] and before["차수"] >= after["차수"]:
        raise ValueError("이후 공고의 차수가 더 높아야 합니다.")
    rows = []
    for label in list(FIELDS)[2:]:
        old, new = before.get(label, ""), after.get(label, "")
        if not old and not new:
            status = "자료 없음"
        elif old == new:
            status = "동일"
        elif not new:
            status = "이후 누락"
        elif not old:
            status = "이전 누락"
        else:
            status = "변경"
        rows.append((label, old, new, status))
    return rows


def attachment_diff(paths):
    if not paths:
        return "<p>규격서 텍스트를 지정하지 않았습니다.</p>"
    lines = [read_text(path).splitlines() for path in paths]
    if any(len(doc) > 5000 or not any(line.strip() for line in doc) for doc in lines):
        raise ValueError("규격서는 비어 있지 않은 5,000줄 이하 텍스트여야 합니다.")
    diff = difflib.unified_diff(*lines, fromfile="이전", tofile="이후", lineterm="")
    changes = []
    for line in diff:
        kind = "old" if line.startswith("-") else "new" if line.startswith("+") else "context"
        changes.append(f'<span class="{kind}">{escape(line)}</span>')
    return "<pre>" + "\n".join(changes) + "</pre>" if changes else "<p>규격서 텍스트가 동일합니다.</p>"


def table_row(label, old, new, status):
    delta = ""
    if label in AMOUNTS and status == "변경":
        amount = int(new[:-1].replace(",", "")) - int(old[:-1].replace(",", ""))
        delta = f"<br><strong>{amount:+,}원</strong>"
    state = {"변경": "changed", "이전 누락": "gap", "이후 누락": "gap"}.get(status, "")
    return (f'<tr class="{state}"><th scope="row">{label}</th>'
            f'<td>{escape(old) or "—"}</td><td>{escape(new) or "—"}{delta}</td><td>{status}</td></tr>')


def report(before, after, paths=None):
    rows = compare(before, after)
    body = "".join(table_row(*values) for values in rows)
    changed = sum(status == "변경" for *_, status in rows)
    gaps = sum(status.endswith("누락") for *_, status in rows)
    title = escape(after.get("공고명") or before.get("공고명") or "입찰공고 비교")
    number = escape(before["공고번호"])
    old, new = before["차수"] or "미기재", after["차수"] or "미기재"
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>공고 비교 · {number}</title>
<style>
*{{box-sizing:border-box}}body{{font:16px/1.6 system-ui,sans-serif;margin:0;color:#183245;background:#f3f6f8;word-break:keep-all;overflow-wrap:anywhere}}
main{{max-width:1050px;margin:auto;background:white;padding:clamp(14px,4vw,52px)}}
header{{border-top:5px solid #15675b}}h1{{font-size:clamp(22px,4vw,34px);margin:.4em 0}}
h2{{font-size:20px;margin:1.6em 0 .5em}}small,strong{{color:#116459}}
div{{overflow:auto}}table{{width:100%;min-width:560px;border-collapse:collapse;table-layout:fixed}}
th,td{{border-bottom:1px solid #dce4e9;text-align:left;padding:11px;vertical-align:top;white-space:pre-wrap}}
thead{{background:#183245;color:white}}thead th:first-child{{width:17%}}thead th:last-child{{width:16%}}
.changed,.new{{background:#e2f6f0;color:#124b40}}.gap{{background:#fff4dc;color:#714915}}
.old{{background:#ffe9e4;color:#882a1b}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f7fa;padding:15px}}
pre span{{display:inline-block;width:100%}}p{{color:#455d70}}tr{{break-inside:avoid}}
@media print{{main{{padding:0}}body{{font-size:11px}}table{{min-width:0}}div{{overflow:visible}}}}
</style></head><body><main><header><p><small>G2B-Diff　/　입찰공고 변경 검토</small></p>
<h1>{title}</h1><p>{number}　·　차수 {old} → {new}</p></header>
<h2>공고 항목　변경 {changed}건 · 한쪽 누락 {gaps}건</h2>
<div><table><thead><tr><th>항목</th><th>이전</th><th>이후</th><th>판정</th></tr></thead>
<tbody>{body}</tbody></table></div>
<p>— 표시는 비교할 값이 없다는 뜻입니다. 누락만으로 조건이 폐지되거나 추가됐다고 판단할 수 없습니다.</p>
<h2>규격서 본문 비교</h2>{attachment_diff(paths)}
<p>지원하는 공고 항목과 별도 입력한 규격서 텍스트만 비교합니다. 제출 전 원공고와 정정공고의 첨부 문서를 대조하세요.</p>
</main></body></html>"""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path, help="이전 공고 JSON 또는 CSV")
    parser.add_argument("after", type=Path, help="이후 공고 JSON 또는 CSV")
    parser.add_argument("--spec", type=Path, nargs=2, metavar=("BEFORE", "AFTER"), help="이전·이후 규격서 텍스트")
    parser.add_argument("-o", "--output", type=Path, required=True, help="새 HTML 파일 경로")
    args = parser.parse_args(argv)
    try:
        if args.output.suffix.lower() != ".html":
            raise ValueError("출력 파일은 .html 확장자여야 합니다.")
        result = report(load(args.before), load(args.after), args.spec)
        with args.output.open("x", encoding="utf-8") as out:
            out.write(result)
    except FileExistsError:
        print("오류: 출력 파일이 존재합니다. 새 이름을 지정하세요.", file=sys.stderr)
        return 2
    except (ValueError, OSError, csv.Error, RecursionError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 2
    print(f"보고서 저장 완료 · {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
