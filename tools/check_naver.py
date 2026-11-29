"""네이버 블로그 본문 검사: HTML 태그·HTML 기호·외부 링크가 남았는지 본다.

사용: PYTHONUTF8=1 python tools/check_naver.py <본문.md 또는 content가 든 .json>
"""
import json, re, sys
raw = open(sys.argv[1], encoding="utf-8").read()
text = json.loads(raw)["content"] if sys.argv[1].endswith(".json") else raw
body = re.sub(r"!\[[^\]]*\]\(media:[^)]*\)", " ", text)
html = re.findall(r"</?[A-Za-z][^<>]*>|<!--|&(?:[A-Za-z]+|#\d+);", body)
links = re.findall(r"https?://\S+|www\.\S+|\]\([^)]*\)|@video[^\n]*|(?:[A-Za-z0-9-]+\.)+(?:com|net|org|kr|io|be|ly|me)(?![A-Za-z])", body)
for name, bad in (("HTML", html), ("링크", links)):
    print(f"{name}: {bad if bad else '없음'}")
print("PASS" if not html and not links else "FAIL")
