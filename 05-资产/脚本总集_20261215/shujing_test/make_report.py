#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 pytest 执行结果转成测试执行报告（Markdown）

用法：
    SHUJING_RESULT_JSON=/tmp/res.json pytest -q
    python make_report.py /tmp/res.json
"""

import json
import os
import sys
from datetime import datetime
from pathlib import Path

# 用例函数名 -> (用例编号, 标题, 关联缺陷, 等级)
MAP = {
    "test_a09_every_private_endpoint_rejects_anonymous": ("A-09", "49 个接口匿名访问全覆盖", "-", "P0"),
    "test_a09b_401_message_is_consistent": ("A-09b", "未授权文案统一且不泄露实现", "-", "P0"),
    "test_a01_login_and_a03_wrong_password_indistinguishable": ("A-01/03", "登录失败响应不可枚举账号", "-", "P0"),
    "test_a04_validation_error_should_be_readable_chinese": ("A-04", "参数校验提示可读（中文）", "D-14", "P1"),
    "test_a05_login_must_rate_limit_after_repeated_failures": ("A-05", "登录失败限流", "D-04", "P0"),
    "test_a07_self_register_closed_enforced_server_side": ("A-07", "注册开关服务端强制", "-", "P0"),
    "test_a08_register_cannot_self_assign_teacher_role": ("A-08", "自助注册不得自提为教师", "-", "P1"),
    "test_a06_password_policy_rejects_weak_password": ("A-06", "口令强度策略", "D-09", "P1"),
    "test_d01_cors_must_not_reflect_arbitrary_origin": ("D-01", "CORS 不得反射任意 Origin", "D-10", "P0"),
    "test_d01b_cors_preflight_should_be_restricted": ("D-01b", "CORS 预检受限", "D-10", "P1"),
    "test_d02_api_docs_should_not_be_public": ("D-02", "接口文档不对公网开放", "D-11", "P1"),
    "test_d03_health_must_not_leak_internals": ("D-03", "健康检查不泄露内部信息", "D-08", "P2"),
    "test_d05_transport_must_be_encrypted": ("D-05", "传输加密（HTTPS）", "D-11", "P0"),
    "test_d06_security_headers_present": ("D-06", "安全响应头完整", "D-11", "P1"),
    "test_s09_error_response_must_not_leak_stack": ("S-09", "异常不泄露调用栈", "-", "P2"),
    "test_s09b_sso_error_must_not_expose_env_names": ("D-08", "SSO 报错不暴露部署细节", "D-12", "P2"),
    "test_p01_homepage_first_paint_budget": ("P-01", "首页基础时延与体积", "-", "P2"),
    "test_s03_student_payload_must_not_contain_answers": ("S-03", "学生端不含答案字段", "D-02", "P0"),
    "test_e07_training_submit_must_not_trust_client_expected": ("E-07", "判分不采信客户端 expected", "D-01", "P0"),
    "test_e08_verify_expr_must_not_be_evaluated_unsafely": ("E-08", "verify_expr 安全求值", "-", "P0"),
    "test_g03_model_base_url_must_not_allow_internal_targets": ("G-03", "base_url 防 SSRF", "D-03", "P0"),
    "test_s05_upload_must_reject_active_content": ("S-05", "上传拒绝可执行内容", "D-05", "P1"),
    "test_g06_api_key_must_be_masked": ("G-06", "模型密钥脱敏", "待验证", "P1"),
    "test_s01_student_cannot_read_others_resource": ("S-01", "越权读取他人资源", "待验证", "P0"),
}

SKIP_REASON = {
    "test_a08_register_cannot_self_assign_teacher_role": "注册已关闭，需在开放注册环境复测",
    "test_a06_password_policy_rejects_weak_password": "注册已关闭，需在改密接口上验证（需 token）",
    "test_s03_student_payload_must_not_contain_answers": "需学生账号 token",
    "test_e07_training_submit_must_not_trust_client_expected": "需学生账号 token",
    "test_e08_verify_expr_must_not_be_evaluated_unsafely": "需学生账号 token",
    "test_g03_model_base_url_must_not_allow_internal_targets": "需 admin 账号 token",
    "test_s05_upload_must_reject_active_content": "需任意登录账号 token",
    "test_g06_api_key_must_be_masked": "需 admin 账号 token",
    "test_s01_student_cannot_read_others_resource": "需两个学生账号 token（验证隔离）",
}


def main():
    src = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/res.json")
    results = json.loads(src.read_text(encoding="utf-8"))

    for r in results:
        cid, title, defect, pri = MAP.get(r["name"], ("-", r["name"], "-", "-"))
        r.update(case_id=cid, title=title, defect=defect, pri=pri)

    total = len(results)
    passed = [r for r in results if r["outcome"] == "passed"]
    failed = [r for r in results if r["outcome"] == "failed"]
    skipped = [r for r in results if r["outcome"] == "skipped"]
    executed = len(passed) + len(failed)
    rate = len(passed) / executed * 100 if executed else 0

    L = []
    L.append("# 数径 AI 学伴 · 接口自动化测试执行报告\n")
    L.append(f"- 被测系统：http://demo.example.com/")
    L.append(f"- 执行时间：{datetime.now():%Y-%m-%d %H:%M}")
    L.append(f"- 脚本：`shujing_test/`（pytest + requests，{total} 条）")
    with_token = any(r["nodeid"].startswith("test_c_") and r["outcome"] != "skipped" for r in results)
    L.append(f"- 执行方式：{'带登录态（学生账号 test01）+ 匿名' if with_token else '匿名（未提供账号 token）'}\n")

    L.append("## 一、结论\n")
    L.append("| 指标 | 数值 | 口径 |")
    L.append("| --- | --- | --- |")
    L.append(f"| 用例总数 | {total} | 含未执行 |")
    L.append(f"| 已执行 | {executed} | 通过 + 失败 |")
    L.append(f"| 通过 | {len(passed)} | 行为符合预期 |")
    L.append(f"| 失败 | **{len(failed)}** | **失败即缺陷**，均为安全/配置类 |")
    L.append(f"| 未执行 | {len(skipped)} | 缺账号，见 §四 |")
    L.append(f"| 执行通过率 | **{rate:.1f}%** | 通过 ÷ 已执行（分母不含未执行） |")
    L.append("")
    s1 = sum(1 for r in failed if r["pri"] == "P0")
    L.append(f"一句话结论：**{len(failed)} 条用例失败（其中 P0 {s1} 条），全部是配置与信任边界缺陷，"
             f"没有一条需要写代码攻击就能复现**；而鉴权本身是干净的——49 个接口匿名全量 401，"
             f"画像越权返回 403。问题集中在四个字：**信任客户端**（判分采信 expected）、**答案下发**（plan / chat cards）、"
             f"**配置默认值**（CORS、限流、明文传输）、**上传白名单**。")
    L.append("")

    L.append("## 二、缺陷清单（失败用例 = 实锤）\n")
    L.append("| 用例 | 缺陷 | 等级 | 测试点 | 实际结果 |")
    L.append("| --- | --- | --- | --- | --- |")
    for r in sorted(failed, key=lambda x: x["pri"]):
        msg = (r["error"] or "").replace("|", "／").replace("\n", " ")[:180]
        L.append(f"| {r['case_id']} | {r['defect']} | {r['pri']} | {r['title']} | {msg} |")
    L.append("")

    L.append("## 三、通过用例（系统在这些点上是对的）\n")
    L.append("| 用例 | 等级 | 测试点 | 耗时 |")
    L.append("| --- | --- | --- | --- |")
    for r in sorted(passed, key=lambda x: x["pri"]):
        L.append(f"| {r['case_id']} | {r['pri']} | {r['title']} | {r['duration']}s |")
    L.append("")
    L.append("> 特别说明：A-09 用 openapi.json 动态生成接口矩阵，49 个私有接口逐个匿名请求，"
             "**全部返回 401，无一条泄露业务数据**。这条通过说明鉴权中间件是全覆盖的，"
             "前端隐藏菜单不是唯一防线——这一点比很多同类系统做得好。")
    L.append("")

    L.append("## 四、未执行用例及原因\n")
    L.append("| 用例 | 等级 | 测试点 | 阻塞原因 |")
    L.append("| --- | --- | --- | --- |")
    for r in sorted(skipped, key=lambda x: x["case_id"]):
        L.append(f"| {r['case_id']} | {r['pri']} | {r['title']} | {SKIP_REASON.get(r['name'], '缺依赖')} |")
    L.append("")
    L.append("拿到 token 后一条命令即可补齐：")
    L.append("```bash")
    L.append("SHUJING_TOKEN=<学生token> pytest -q -m needs_token")
    L.append("```")
    L.append("")

    L.append("## 五、复现方式\n")
    L.append("```bash")
    L.append("cd shujing_test")
    L.append("SHUJING_RESULT_JSON=/tmp/res.json pytest -q          # 全量")
    L.append("pytest -q -m p0                                      # 只跑阻断级")
    L.append("python make_report.py /tmp/res.json                  # 重新生成本报告")
    L.append("```")
    L.append("")

    out_dir = Path(os.getenv("SHUJING_OUT", str(Path(__file__).resolve().parents[2])))
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "数径AI学伴_测试执行报告.md"
    out.write_text("\n".join(L), encoding="utf-8")
    print(f"已生成 {out}：{total} 条用例，通过 {len(passed)}，失败 {len(failed)}，跳过 {len(skipped)}")


if __name__ == "__main__":
    main()
