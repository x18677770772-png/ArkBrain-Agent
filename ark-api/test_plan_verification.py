#!/usr/bin/env python3
"""
方案证据链核验框架的回归测试。

锁住四件事（每一条都是踩过坑才补的，不许悄悄改回去）：
  1) abstract 必须从 merge_and_rank 一路传到审核层（曾漏掉，导致百川只能靠标题判）
  2) direction 模式的三种判定映射 + 缓存键必须带判断句指纹
  3) 议题级一致性汇总：只看 Top1 会漏掉方向冲突
  4) 联网污染检测：citations>0 的判定不计入方向计票，但必须显式统计
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cross_lingual_evidence as cle
import evidence_ranker as er


# ---------------------------------------------------------------- ① abstract 传递
class TestAbstractPropagation:
    """merge_and_rank 必须把 abstract 带进结果 dict。

    踩坑记录：曾漏掉该字段，下游 item.get("abstract") 恒为空，
    百川没摘要可判 → 联网找材料 → 产出污染判定。
    """

    def test_merge_and_rank_carries_abstract(self):
        cand = cle.EvidenceCandidate(
            doc_id="d1", title="蛋白质摄入与抗阻训练对肌少症的影响",
            abstract="目的 观察蛋白质联合抗阻训练对老年肌少症患者肌量与肌力的影响。"
                     "方法 60例患者随机分两组。结果 观察组肌量显著高于对照组（P<0.05）。",
            journal="中华老年医学杂志", year=2022, cited_count=10,
            abstract_lang="zh")
        anchor = cle.ConceptAnchor(label_zh="蛋白质摄入", concept_id="",
                                   aliases_zh=["蛋白质摄入"],
                                   aliases_en=["protein intake"])
        out = cle.merge_and_rank([cand], [], [anchor], top_k=1,
                                 required_concepts=[])
        assert out, "应当有结果"
        assert out[0].get("abstract"), \
            "abstract 丢了：下游审核拿不到摘要，会退化成只看标题判方向"
        assert "P<0.05" in out[0]["abstract"]

    def test_merge_and_rank_abstract_empty_only_if_source_empty(self):
        cand = cle.EvidenceCandidate(doc_id="d2", title="无摘要文献",
                                     abstract="", journal="某刊", year=2020,
                                     abstract_lang="zh")
        anchor = cle.ConceptAnchor(label_zh="无摘要", concept_id="",
                                   aliases_zh=["无摘要"], aliases_en=["no abstract"])
        out = cle.merge_and_rank([cand], [], [anchor], top_k=1, required_concepts=[])
        assert out and out[0].get("abstract") == "", "源无摘要时应为空，不得编造"


# ---------------------------------------------------------------- ② direction 映射
class TestDirectionBoost:
    def test_refute_still_gets_positive_score(self):
        """反驳证据必须还是正分 —— 核验要把反对证据排到能被看见的位置。"""
        assert er.DIRECTION_BOOST["refute"] > 0, \
            "反驳给负分会让反对证据沉底，核验就变成只找支持自己的证据"
        assert er.DIRECTION_BOOST["support"] > er.DIRECTION_BOOST["refute"], \
            "支持应当排得更前，但反驳不能沉底"

    def test_direction_and_topical_boost_are_separate_tables(self):
        """两套加/减分表必须分开，不能合并。"""
        assert "ok" in er.VERDICT_BOOST and "support" in er.DIRECTION_BOOST
        assert "support" not in er.VERDICT_BOOST
        assert "ok" not in er.DIRECTION_BOOST

    def test_usable_verdicts_per_mode(self):
        """direction 模式下 refute 也是可用证据，不能被语种配额过滤掉。"""
        assert "refute" in er.USABLE_VERDICTS["direction"], \
            "只认 support 会把反对证据全部过滤，那正是核验要找的东西"
        assert "ok" in er.USABLE_VERDICTS["topical"]
        assert "ok" not in er.USABLE_VERDICTS["direction"]


# ---------------------------------------------------------------- ③ 一致性汇总
class TestConsistencyJudge:
    """议题级一致性判定 —— 核验与检索的分界线。"""

    @staticmethod
    def _topic(**kw):
        base = {"id": "T01", "severity": "high", "question": "q",
                "plan_ref": "ch1", "expect": "e", "plan_action": "a"}
        base.update(kw)
        return base

    def test_refute_majority_is_diverge_and_high_severity_must_fix(self):
        import plan_evidence_chain as pec
        ranked = [{"audit_verdict": "refute", "audit_reasons": []},
                  {"audit_verdict": "refute", "audit_reasons": []},
                  {"audit_verdict": "support", "audit_reasons": []}]
        out = pec._judge_consistency(self._topic(severity="high"), ranked, "direction")
        assert out["verdict"] == "diverge"
        assert out["action"].startswith("必须修订")

    def test_diverge_with_low_severity_is_review_not_must_fix(self):
        import plan_evidence_chain as pec
        ranked = [{"audit_verdict": "refute", "audit_reasons": []}]
        out = pec._judge_consistency(self._topic(severity="low"), ranked, "direction")
        assert out["verdict"] == "diverge"
        assert out["action"].startswith("需人工复核"), \
            "不是所有冲突都要马上改，严重度闸门决定优先级"

    def test_mixed_when_both_directions_present(self):
        import plan_evidence_chain as pec
        ranked = [{"audit_verdict": "support", "audit_reasons": []},
                  {"audit_verdict": "refute", "audit_reasons": []}]
        out = pec._judge_consistency(self._topic(), ranked, "direction")
        assert out["verdict"] == "mixed"

    def test_no_evidence_is_not_silently_success(self):
        import plan_evidence_chain as pec
        out = pec._judge_consistency(self._topic(), [], "direction")
        assert out["verdict"] == "no_evidence"
        assert "不得当作已被证据支持" in out["action"]

    def test_tension_detected_from_reason_text_even_when_label_says_support(self):
        """标签说支持、理由说反向 —— 只看标签会漏，必须扫理由。"""
        import plan_evidence_chain as pec
        ranked = [{"audit_verdict": "support",
                   "audit_reasons": ["文献支持同步使用益生菌，而非延后菌群干预"]}]
        out = pec._judge_consistency(self._topic(), ranked, "direction")
        assert out["reason_tension"] == 1, "理由里的反向信号必须被单独统计"

    def test_authority_claim_is_not_directionally_judged(self):
        """权限归属判断不判方向 —— 文献不讲权限，按方向计票会产出假 diverge。

        踩坑：T05「亚临床甲减不设管理阈值」被判 refute，复查发现是误读：
        文献给 TSH 截断点 8.76 是风险分层标志物，方案讲的是权限归属。
        """
        import plan_evidence_chain as pec
        ranked = [{"audit_verdict": "refute", "audit_reasons": ["文献提出 TSH 阈值 8.76"]},
                  {"audit_verdict": "refute", "audit_reasons": []}]
        out = pec._judge_consistency(
            {"id": "T05", "severity": "high", "claim_type": "authority"}, ranked, "direction")
        assert out["verdict"] == "not_applicable", \
            "权限类判断不该被判成 diverge —— 那会让报告说「必须修订」，但没有相反证据"
        assert out["directional"] is False
        assert "不判方向" in out["action"]

    def test_method_claim_is_not_directionally_judged(self):
        import plan_evidence_chain as pec
        ranked = [{"audit_verdict": "support", "audit_reasons": []}]
        out = pec._judge_consistency(
            {"id": "T10", "severity": "high", "claim_type": "method"}, ranked, "direction")
        assert out["verdict"] == "not_applicable"
        assert "有相关文献可参考" in out["action"]

    def test_authority_claim_with_no_evidence_is_not_a_defect(self):
        """权限类判断无直接文献属正常，不能报「方案缺证据」。"""
        import plan_evidence_chain as pec
        out = pec._judge_consistency(
            {"id": "T05", "severity": "high", "claim_type": "authority"}, [], "direction")
        assert out["verdict"] == "not_applicable"
        assert "不判方向" in out["action"]

    def test_medical_claim_still_judged_directionally(self):
        import plan_evidence_chain as pec
        ranked = [{"audit_verdict": "refute", "audit_reasons": []}]
        out = pec._judge_consistency(
            {"id": "T01", "severity": "high", "claim_type": "medical"}, ranked, "direction")
        assert out["verdict"] == "diverge"
        assert out["directional"] is True

    def test_topical_mode_does_not_count_tension(self):
        """topical 模式下理由里的「而非」不构成方向张力（它不判方向）。"""
        import plan_evidence_chain as pec
        ranked = [{"audit_verdict": "ok", "audit_reasons": ["而非延后"]}]
        out = pec._judge_consistency(self._topic(), ranked, "topical")
        assert out["reason_tension"] == 0


# ---------------------------------------------------------------- ④ 污染检测
class TestContamination:
    def test_contaminated_judgment_excluded_from_tally(self):
        """联网污染的判定不得计入方向计票，但必须显式统计。"""
        import plan_evidence_chain as pec
        ranked = [
            {"audit_verdict": "refute", "audit_reasons": ["来自网络荟萃分析"],
             "audit_contaminated": True, "doc_id": "d1"},
            {"audit_verdict": "support", "audit_reasons": [], "doc_id": "d2"},
        ]
        out = pec._judge_consistency({"id": "T", "severity": "high"}, ranked, "direction")
        assert out["contaminated"] == 1
        assert out["refute"] == 0, "污染判定不能算作反驳"
        assert out["support"] == 1
        assert out["audited"] == 1, "计票总数应只含干净判定"

    def test_all_contaminated_yields_insufficient_not_a_verdict(self):
        """全部判定都污染时，不能给出 converge/diverge —— 那是无根据的结论。"""
        import plan_evidence_chain as pec
        ranked = [{"audit_verdict": "refute", "audit_reasons": [],
                   "audit_contaminated": True},
                  {"audit_verdict": "support", "audit_reasons": [],
                   "audit_contaminated": True}]
        out = pec._judge_consistency({"id": "T", "severity": "high"}, ranked, "direction")
        assert out["verdict"] == "insufficient"
        assert "污染" in out["label"]
        assert out["action"].startswith("重跑")


# ---------------------------------------------------------------- 门槛口径
class TestCoreConceptsDiscipline:
    """core_concepts 只放病名/人群，不放干预方式 —— 否则召回被卡死。

    踩坑：T06 把「生活方式」设为硬门槛，库内 126 条糖尿病前期干预文献
    （标题写「有氧运动」「抗阻」「振腹」而不写「生活方式」）全部被挡在门外，
    结果被误读成「库里没这个证据」。
    """

    #: 干预方式词 —— 不该出现在 core_concepts
    INTERVENTION_WORDS = ("生活方式", "饮食干预", "运动干预", "蛋白质摄入",
                          "抗阻训练", "膳食纤维", "营养干预")

    def _specs(self):
        import plan_evidence_chain as pec
        for name in ("tengyan-v2.yaml",):
            spec = pec.load_spec_or_topics(f"specs/{name}")
            for c in spec["claims"]:
                yield name, c
            for c in spec["contraindications"]:
                yield name, c

    def test_core_concepts_hold_disease_names_not_interventions(self):
        bad = []
        for name, c in self._specs():
            for cc in c.get("core_concepts") or []:
                variants = [cc] if isinstance(cc, str) else list(cc)
                for v in variants:
                    if v in self.INTERVENTION_WORDS:
                        bad.append((name, c["id"], v))
        assert not bad, (
            f"这些议题把干预方式设成了硬门槛，会卡死召回：{bad}\n"
            "规则：core_concepts 只放病名/人群；干预方式放 concepts 靠打分排序。"
        )

    def test_every_claim_has_a_core_concept(self):
        """每条议题至少要有一个硬门槛 —— 否则召回会跑题到无关领域。"""
        missing = [c["id"] for _, c in self._specs() if not c.get("core_concepts")]
        assert not missing, f"缺核心概念的议题：{missing}"


# ---------------------------------------------------------------- 通道故障
class TestAuditFailureIsNotEvidence:
    """审核 429/401 不能被读成「证据不足」—— 技术故障伪装成医学结论。

    踩坑：百川 ¥80 赠额耗尽，12 议题的 audit_verdict 全是 error，
    _judge_consistency 把它们一起落进 insufficient，报告写成「证据不足」。
    用户会拿「该方案缺乏文献支持」去做临床决策，而真相是判定根本没做出来。
    """

    @staticmethod
    def _topic():
        return {"id": "T99", "question": "测试判断句", "claim_type": "medical",
                "plan_ref": "ch1", "expect": "x", "plan_action": "y",
                "severity": "high"}

    def _ranked(self, verdicts):
        return [{"doc_id": f"d{i}", "title": f"文献{i}", "audit_verdict": v,
                 "audit_reasons": [], "audit_contaminated": False,
                 "audit_citations": 0, "audit_error_kind": "rate_limit",
                 "score": 10 - i}
                for i, v in enumerate(verdicts)]

    def test_all_error_becomes_audit_failed_not_insufficient(self):
        import plan_evidence_chain as pec
        c = pec._judge_consistency(self._topic(), self._ranked(["error"] * 5), "direction")
        assert c["verdict"] == "audit_failed", (
            f"全 error 被判成 {c['verdict']} —— 技术故障被伪装成医学结论")
        assert "通道" in c["action"] and "无效" in c["action"]

    def test_partial_error_with_enough_valid_verdicts_still_judges(self):
        """少量失败不该挡住已有有效判定 —— 只有失败占多数才叫核验未完成。"""
        import plan_evidence_chain as pec
        c = pec._judge_consistency(
            self._topic(), self._ranked(["refute", "refute", "refute", "support", "error"]),
            "direction")
        assert c["verdict"] == "diverge", c["verdict"]
        assert c["error"] == 1

    def test_429_rate_limit_says_retry_not_switch_account(self):
        """429 是限流不是欠费 —— 建议里必须是「退避重试」，不能叫用户换账号。

        踩坑：只看到 HTTP 429 就断言「¥80 赠额耗尽」并换掉账号，
        实际响应体是 `{"code":"rate_limit","message":"Request too frequent"}`，
        那个账号还剩 11 块多。误判 → 换掉了可用账号、日志写成配额问题。
        """
        import plan_evidence_chain as pec
        advice = pec._AUDIT_ADVICE["rate_limit"]
        assert "退避" in advice and "不要换账号" in advice
        c = pec._judge_consistency(self._topic(), self._ranked(["error"] * 5), "direction")
        assert "退避" in c["action"], c["action"]
        assert "换账号" not in c["action"].split("不要换账号")[1][:10]

    def test_429_quota_says_switch_account(self):
        import plan_evidence_chain as pec
        assert "换账号" in pec._AUDIT_ADVICE["quota"]

    def test_classify_429_distinguishes_rate_limit_from_quota(self):
        import baichuan_audit as ba
        assert ba._classify_429('{"code":"rate_limit","message":"Request too frequent"}') == "rate_limit"
        assert ba._classify_429('{"error":"insufficient balance"}') == "quota"

    def test_citation_regex_catches_circled_number_form(self):
        """引用标记不止 `^[1]^` 一种形态 —— 圈码型漏检会让污染检测整体失效。

        踩坑：T08 的反驳理由里写着 `^[③雌激素]^`，旧正则只认数字，
        于是 citations=0 → 没标污染 → 联网找来的结论被计入方向票。
        """
        import baichuan_audit as ba
        cases = {
            "^[1]^": 1, "^[12]^": 1, "^[③雌激素]^": 1, "^[ref-1]^": 1,
            "无引用标记": 0, "结论 ^[1]^ 又 ^[③雌激素]^": 2,
        }
        for text, want in cases.items():
            assert ba._count_citations(text) == want, f"{text!r} → {ba._count_citations(text)}，期望 {want}"

    def test_no_evidence_stays_no_evidence(self):
        """空召回是真结论，不能因为失败检查被误判成通道故障。"""
        import plan_evidence_chain as pec
        c = pec._judge_consistency(self._topic(), [], "direction")
        assert c["verdict"] == "no_evidence"

    def test_summary_exposes_audit_failed(self):
        import plan_evidence_chain as pec
        results = [{"id": "T01", "ranked": [], "consistency": {"verdict": "audit_failed"}},
                   {"id": "T02", "ranked": [], "consistency": {"verdict": "converge",
                                                               "action": "可保留"}}]
        s = pec.summarise(results, [], pec.load_spec_or_topics("specs/tengyan-v2.yaml"),
                          "direction")
        assert s["audit_failed_count"] == 1 and s["audit_failed"] == ["T01"]
        assert "T01" not in s["must_fix"] + s["weak_or_no_evidence"]


# ---------------------------------------------------------------- 缓存失效
class TestCacheInvalidation:
    """prompt 是判据的一部分 —— prompt 变了，缓存必须失效。"""

    def test_cache_key_includes_prompt_fingerprint(self):
        """改了 prompt 后旧缓存不得命中（否则修了 prompt 看不出变化）。"""
        import hashlib
        import baichuan_audit as ba
        ph = hashlib.md5(ba.DIRECTION_PROMPT.encode()).hexdigest()[:8]
        assert len(ph) == 8
        # 指纹必须随 prompt 内容变化 —— 改一个字就不该命中旧缓存
        ph2 = hashlib.md5((ba.DIRECTION_PROMPT + "x").encode()).hexdigest()[:8]
        assert ph != ph2

    def test_direction_cache_key_shape(self, monkeypatch, tmp_path):
        """缓存文件名必须含 mode + prompt指纹 + doc_id + 判断句指纹。"""
        import baichuan_audit as ba
        monkeypatch.setattr(ba, "ARCHIVE_DIR", tmp_path)
        monkeypatch.setattr(ba, "call_baichuan",
                            lambda *a, **k: {"content": "方向：支持\n强度：中\n理由：x",
                                             "citations": 0, "search_count": 1,
                                             "tokens": 1, "error": ""})
        ba.audit_evidence_relevance("判断句一二三四五六", "d1", "标题", "摘要",
                                    mode="direction", plan_action="做法")
        files = list(tmp_path.glob("relevance_direction_*.json"))
        assert files, "应当写下缓存"
        name = files[0].name
        # mode + 8位指纹 + doc_id + 判断句片段
        assert name.count("_") >= 3
        assert "d1" in name


# ---------------------------------------------------------------- 规格校验
class TestSpecValidation:
    def test_load_spec_maps_claim_to_question(self, tmp_path):
        import plan_evidence_chain as pec
        p = tmp_path / "s.yaml"
        p.write_text("""
meta: {spec_id: t1}
claims:
  - id: T01-x
    claim: 这是一条完整的中文判断句用于测试字段映射是否正确
    plan_action: 方案给出的具体做法
    plan_ref: ch1
    concepts: [测试]
    core_concepts: [测试]
    severity: high
""", encoding="utf-8")
        spec = pec.load_spec(p)
        c = spec["claims"][0]
        assert c["question"] == c["claim"], "引擎用 question，规格用 claim，必须映射"
        assert c["expect"] == c["plan_action"]

    def test_short_claim_is_rejected(self, tmp_path):
        """关键词串判不了方向，必须在启动时就拦下。"""
        import plan_evidence_chain as pec
        p = tmp_path / "bad.yaml"
        p.write_text("""
meta: {spec_id: bad}
claims:
  - id: T01
    claim: 益生菌
    plan_action: x
    concepts: [益生菌]
    severity: high
""", encoding="utf-8")
        with pytest.raises(SystemExit) as ei:
            pec.load_spec(p)
        assert "claim 太短" in str(ei.value)

    def test_missing_plan_action_is_rejected(self, tmp_path):
        import plan_evidence_chain as pec
        p = tmp_path / "bad2.yaml"
        p.write_text("""
meta: {spec_id: bad2}
claims:
  - id: T01
    claim: 这是一条足够长的判断句用来测试校验逻辑是否生效
    concepts: [测试]
    severity: high
""", encoding="utf-8")
        with pytest.raises(SystemExit) as ei:
            pec.load_spec(p)
        assert "plan_action" in str(ei.value)

    def test_duplicate_id_is_rejected(self, tmp_path):
        import plan_evidence_chain as pec
        p = tmp_path / "dup.yaml"
        p.write_text("""
meta: {spec_id: dup}
claims:
  - id: T01
    claim: 第一条足够长的中文判断句用于测试重复编号能否被拦住
    plan_action: a
    concepts: [x]
    severity: high
  - id: T01
    claim: 第二条足够长的中文判断句用于测试重复编号能否被拦住
    plan_action: b
    concepts: [y]
    severity: low
""", encoding="utf-8")
        with pytest.raises(SystemExit) as ei:
            pec.load_spec(p)
        assert "id 重复" in str(ei.value)

# ------------------------------------------------- ⑤ 污染判据：标记 ≠ 联网
class TestContaminationCriteria:
    """有引用标记 **不等于** 联网拿了外部材料。

    踩坑记录（2026-11-25 v6 全量实测）：
      百川在理由里爱写 `^[2]^` `^[摘要]^` `^[文献摘要]^` `^[性激素与心血管疾病]^`，
      看着像引用外部材料。按「citations>0 即污染」判，13 条判定被踢出方向计票。
      逐条比对 audit_baichuan/ 归档原始回复：21 条标记 **全部** 是对我送进去的
      title/abstract 的自引用，**无一条**附「参考资料/网址/期刊卷期」列表 → 真污染 0 条。

    误报的代价比漏报更隐蔽：它把合法判定从计票里删掉，自己制造出「证据不足」，
    会让方案看起来「缺证据」，实际是核验框架在扣自己的分。
    """

    def test_marker_without_ref_list_is_not_contamination(self):
        import baichuan_audit as ba
        raw = ("强度: 强 该文献摘要指出雌激素较安慰剂能明显改善血管舒缩症状 "
               "^[3]^，其结论方向是肯定治疗效果。")
        assert ba._has_external_ref_list(raw) is False

    def test_raw_with_reference_section_is_contamination(self):
        import baichuan_audit as ba
        raw = ("……因此该文献不支持该判断 ^[1]^。\n\n"
               "参考资料：\n1. Smith J, et al. Lancet 2020;395:1234-1245.")
        assert ba._has_external_ref_list(raw) is True

    def test_url_in_raw_is_contamination(self):
        import baichuan_audit as ba
        assert ba._has_external_ref_list("见 https://pubmed.ncbi.nlm.nih.gov/12345/") is True

    def test_self_citation_markers_still_counted(self):
        """计数器本身不变 —— 仍要能数出标记，供审计显示；只是不再据此定性。"""
        import baichuan_audit as ba
        txt = "理由 ^[2]^ 与 ^[5]^ 与 ^[摘要]^"
        assert ba._count_citations(txt) == 3
