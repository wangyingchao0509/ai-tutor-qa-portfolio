#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DEF-20261223-01 / -02 复测脚本（2026-12-24）

对应 复测用例_20261224.md：
  RT-01 并发空文本回归（DEF-20261223-02）
  RT-02 曾失败 16 张：并发 vs 串行一致性（DEF-20261223-02）
  RT-03 重复输出高发 3 张：img053/065/146（DEF-20261223-01）
  RT-04 全量膨胀/重复扫描

用法（地址/账号走环境变量，勿写死）：
  export SHUJING_BASE_URL=http://<test-host>
  export SHUJING_USER=test01
  export SHUJING_PASSWORD='<password>'
  # 全量并发 3 轮（RT-01 + RT-04，约 3×10min）
  python retest_defects_20261224.py --images 1-158 --workers 4 --rounds 3 --out retest_full_20261224.json
  # 3 张高发图（RT-03，建议各跑并发+串行）
  python retest_defects_20261224.py --images 53,65,146 --workers 4 --rounds 3 --out retest_dup_20261224.json
  python retest_defects_20261224.py --images 53,65,146 --workers 1 --rounds 3 --out retest_dup_seq_20261224.json
  # 16 张曾失败图串行（RT-02）
  python retest_defects_20261224.py --images 51,62,69,70,76,77,93,96,101,105,110,115,122,134,136,151 --workers 1 --rounds 1

输入：--img-dir（默认 rot）下的 imageN.jpeg（原图，未入库）；--truth-dir（默认 truth）下 imgNNN.txt 用于粗算膨胀比。
输出：JSON（逐次记录 + 汇总 + PASS/FAIL），退出码 0=全 PASS，1=有 FAIL。
"""
import argparse
import json
import os
import re
import statistics
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

# 16 张在 4 并发下曾静默空文本的图（DEF-20261223-02）
FALLBACK_IMAGES = [51, 62, 69, 70, 76, 77, 93, 96, 101, 105, 110, 115, 122, 134, 136, 151]
# 3 张曾复读/膨胀的图（DEF-20261223-01）
DUP_IMAGES = [53, 65, 146]


def parse_images(spec):
    out = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return sorted(set(out))


def truth_len(truth_dir, n):
    """粗略真值长度：去页眉行与整行括号备注后去空白计字（与评测 norm 近似，仅用于膨胀比）"""
    p = os.path.join(truth_dir, f"img{n:03d}.txt")
    if not os.path.exists(p):
        return 0
    keep = []
    for line in open(p, encoding="utf-8"):
        s = line.strip()
        if not s:
            continue
        if s.startswith("（") and s.endswith("）"):
            continue
        if re.fullmatch(r"[四五]年级\s*[上下]册", s) or re.fullmatch(r"第\d+页", s):
            continue
        keep.append(s)
    return len(re.sub(r"\s+", "", "".join(keep)))


def analyze(text, tlen):
    """重复/膨胀指标"""
    lines = [re.sub(r"\s+", "", l) for l in text.splitlines() if l.strip()]
    n = len(lines)
    uniq = len(set(lines))
    cnt = Counter(lines)
    top_line, top_n = cnt.most_common(1)[0] if cnt else ("", 0)
    dup_ratio = round(1 - uniq / n, 3) if n else 0.0
    ratio = round(len(text) / tlen, 2) if tlen else None
    return {
        "行数": n, "唯一行": uniq, "重复行占比": dup_ratio,
        "最高重复行次数": top_n, "最高重复行摘要": top_line[:40],
        "膨胀比": ratio,
    }


def login(base, user, pwd):
    r = requests.post(f"{base}/api/auth/login", json={"username": user, "password": pwd}, timeout=30)
    r.raise_for_status()
    return r.json()["accessToken"]


def upload_once(base, tok, img_path, timeout):
    name = os.path.basename(img_path)
    t0 = time.perf_counter()
    try:
        with open(img_path, "rb") as fh:
            r = requests.post(
                f"{base}/api/attachments/upload",
                headers={"Authorization": f"Bearer {tok}"},
                files={"file": (name, fh, "image/jpeg")}, timeout=timeout)
        dt = round((time.perf_counter() - t0) * 1000)
        body = r.json() if r.status_code == 200 else {}
        return r.status_code, dt, body, ""
    except Exception as e:  # noqa: BLE001
        dt = round((time.perf_counter() - t0) * 1000)
        return 0, dt, {}, str(e)[:200]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--images", default="1-158", help="如 1-158 或 53,65,146")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--rounds", type=int, default=1)
    ap.add_argument("--img-dir", default="rot")
    ap.add_argument("--truth-dir", default="truth")
    ap.add_argument("--out", default="retest_20261224.json")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--inflate-max", type=float, default=4.0, help="全量膨胀比告警阈值（默认 4.0，原复读为 7–9）")
    ap.add_argument("--strict-max", type=float, default=3.0, help="DUP_IMAGES 严格膨胀比阈值（原复读 7–9×，正常重试输出约 1.8–2.3×）")
    ap.add_argument("--dup-max", type=float, default=0.30, help="重复行占比阈值")
    ap.add_argument("--line-rep-max", type=int, default=5, help="单行重复次数阈值")
    ap.add_argument("--keep-text", action="store_true", help="异常条保存文本前 500 字")
    args = ap.parse_args()

    base = os.getenv("SHUJING_BASE_URL", "http://demo.example.com").rstrip("/")
    user = os.getenv("SHUJING_USER", "test01")
    pwd = os.getenv("SHUJING_PASSWORD", "")
    if not pwd:
        sys.exit("缺少 SHUJING_PASSWORD 环境变量（勿写死在脚本里）")
    images = parse_images(args.images)
    strict = set(DUP_IMAGES) & set(images)
    print(f"target={len(images)} workers={args.workers} rounds={args.rounds} base={base}", flush=True)

    tok = login(base, user, pwd)
    rows = []
    for rd in range(1, args.rounds + 1):
        def one(n):
            p = os.path.join(args.img_dir, f"image{n}.jpeg")
            code, dt, body, err = upload_once(base, tok, p, args.timeout)
            text = (body.get("extractedText") or "")
            meta = body.get("meta") or {}
            eng = meta.get("engine", "") or ""
            rec = {"轮": rd, "图": f"img{n:03d}", "HTTP": code, "耗时ms": dt, "engine": eng,
                   "文本长度": len(text), "错误": err}
            if err:
                rec["异常"] = ["HTTP_FAIL"]
                return rec
            tlen = truth_len(args.truth_dir, n)
            m = analyze(text, tlen)
            rec.update({"真值长度": tlen, **m})
            anoms = []
            if code != 200:
                anoms.append("HTTP_NOT_200")
            if not text.strip():
                anoms.append("EMPTY")
            if "fallback" in eng.lower():
                anoms.append("FALLBACK")
            if m["膨胀比"] is not None and m["膨胀比"] >= (args.strict_max if n in strict else args.inflate_max):
                anoms.append("INFLATE_STRICT" if n in strict else "INFLATE")
            if m["重复行占比"] >= args.dup_max or m["最高重复行次数"] >= args.line_rep_max:
                anoms.append("REPEAT")
            rec["异常"] = anoms
            if anoms and args.keep_text:
                rec["文本前500"] = text[:500]
            return rec

        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = [ex.submit(one, n) for n in images]
            for k, f in enumerate(as_completed(futs), 1):
                rec = f.result()
                rows.append(rec)
                tag = ",".join(rec["异常"]) or "ok"
                print(f"[r{rd} {k}/{len(images)}] {rec['图']} HTTP={rec['HTTP']} {rec['耗时ms']}ms "
                      f"字数={rec['文本长度']} 膨胀={rec.get('膨胀比')} {tag}", flush=True)

    def cnt(code):
        return sum(1 for r in rows if code in r["异常"])

    summary = {
        "目标图数": len(images), "并发": args.workers, "轮数": args.rounds, "总请求数": len(rows),
        "空文本数": cnt("EMPTY"), "fallback数": cnt("FALLBACK"), "HTTP失败数": cnt("HTTP_NOT_200") + cnt("HTTP_FAIL"),
        "膨胀超阈数": cnt("INFLATE") + cnt("INFLATE_STRICT"), "重复超阈数": cnt("REPEAT"),
        "高发图严格膨胀超阈": [r["图"] for r in rows if "INFLATE_STRICT" in r["异常"]],
        "重复超阈图": sorted(set(r["图"] for r in rows if "REPEAT" in r["异常"])),
        "耗时ms": {"P50": round(statistics.median([r["耗时ms"] for r in rows])),
                   "MAX": max(r["耗时ms"] for r in rows)},
        "阈": {"全量膨胀比>=": args.inflate_max, "高发图膨胀比>": args.strict_max,
               "重复行占比>=": args.dup_max, "单行重复次数>=": args.line_rep_max},
    }
    checks = {
        "RT-01 并发空文本回归(DEF-02)": summary["空文本数"] == 0 and summary["fallback数"] == 0 and summary["HTTP失败数"] == 0,
        "RT-03/04 重复膨胀回归(DEF-01)": summary["膨胀超阈数"] == 0 and summary["重复超阈数"] == 0,
    }
    summary["checks"] = {k: ("PASS" if v else "FAIL") for k, v in checks.items()}
    summary["overall"] = "PASS" if all(checks.values()) else "FAIL"
    out = {"环境": {"base": base, "workers": args.workers, "rounds": args.rounds},
           "summary": summary, "rows": rows}
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("\n=== SUMMARY ===")
    for k, v in summary["checks"].items():
        print(f"  {k}: {v}")
    print(f"  overall: {summary['overall']}  -> {args.out}")
    print(json.dumps({k: v for k, v in summary.items() if k != "checks"}, ensure_ascii=False))
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
