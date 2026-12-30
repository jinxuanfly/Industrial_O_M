#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成扩样 60 点评分主集的匿名双人盲评包（离线，不调用 API）。

输入只读：
- 扩样主实验_v04_20261222/运行结果_恢复04/运行汇总.json
- 扩展准备_20261221/评分主集_60_20261221_冻结.json
- 扩样主实验_v04_20261222/输入包_仅原图与规则.json
- 扩展参考准备_20261221/原图/Nxxx_visible.png、Nxxx_infrared.png

输出：
- 扩样盲评_20261223/盲评包_20261223/ 供两位评分者独立使用
- 扩样盲评_20261223/研究者保管_匿名映射.json
- 扩样盲评_20261223/代码层判定清单_研究者保管.json
- 扩样盲评_20261223/盲评包_清单与校验.json
- 扩样盲评_20261223/准备记录_20261223.md

匿名化规则：
- 仅对 60 个点位 × 三条件中代码层结构有效的输出入包；
- 随机打乱展示顺序，编号 S001—S158；
- 包内不含点位、条件、模型、调用次数、运行顺序；
- 任务引用标签统一替换为 R1—R4（review_target/T1→R1 等），
  仅改标签不改语义；原文哈希和映射保留在研究者保管文件中；
- 代码层结构或流程失败的 22 个槽位不入包，由研究者按预登记计失败并计入 180 分母。
"""
import hashlib
import json
import re
import secrets
import shutil
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(r'E:\Industrial O&M')
BASE = ROOT / '实验/Q1候选普查_20261202'
STAGE = BASE / '扩样主实验_v04_20261222'
RUN_SUMMARY = STAGE / '运行结果_恢复04' / '运行汇总.json'
SAMPLE_FILE = BASE / '扩展准备_20261221' / '评分主集_60_20261221_冻结.json'
INPUT_PACKAGE = STAGE / '输入包_仅原图与规则.json'
OUT_ROOT = BASE / '扩样盲评_20261223'
KIT = OUT_ROOT / '盲评包_20261223'
OLD_KIT = BASE / '主实验盲评_20261220' / '盲评包_20261220'

CONDITIONS = ['C0_single_agent', 'C1_sequential_mas', 'C2_proposed']
COND_LABEL = {
    'C0_single_agent': 'C0 Single-Role Reviewer',
    'C1_sequential_mas': 'C1 Sequential-MAS',
    'C2_proposed': 'C2 Proposed Collaboration',
}
ALIASES = {
    'review_target': 'R1',
    'review_candidate': 'R2',
    'review_same_section': 'R3',
    'review_screening': 'R4',
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode('utf-8')).hexdigest()


def anonymize_obj(obj):
    """递归替换任务引用标签；只改标签，不改语义。"""
    if isinstance(obj, str):
        s = obj
        for old, new in ALIASES.items():
            s = s.replace(old, new)
        s = re.sub(r'\bT([1-4])\b', r'R\1', s)
        return s
    if isinstance(obj, list):
        return [anonymize_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: anonymize_obj(v) for k, v in obj.items()}
    return obj


def md_escape(s) -> str:
    return str(s).replace('|', '\\|').replace('\n', ' ').strip()


def parse_positive_int(v, default=0):
    try:
        return int(v)
    except Exception:
        return default


def main():
    if OUT_ROOT.exists():
        raise FileExistsError('输出目录已存在，不覆盖: ' + str(OUT_ROOT))
    OUT_ROOT.mkdir(parents=True)
    KIT.mkdir()
    (KIT / '图片').mkdir()
    (KIT / '匿名输出').mkdir()
    (OUT_ROOT / '回收').mkdir()
    (OUT_ROOT / '分析').mkdir()

    now_cn = datetime.now(timezone(timedelta(hours=8))).isoformat()
    sample = json.loads(SAMPLE_FILE.read_text(encoding='utf-8'))
    summary = json.loads(RUN_SUMMARY.read_text(encoding='utf-8'))
    package = json.loads(INPUT_PACKAGE.read_text(encoding='utf-8'))

    if not summary.get('script_completed') or len(summary.get('runs', [])) != 360:
        raise ValueError('主实验运行汇总不完整，拒绝生成盲评包')
    entries = sample['entries']
    sample_ids = [e['slot'] for e in entries]
    if len(sample_ids) != 60 or len(set(sample_ids)) != 60:
        raise ValueError('评分主集不是60个唯一点位')
    package_cases = {c['id']: c for c in package['cases']}
    if any(cid not in package_cases for cid in sample_ids):
        raise ValueError('评分主集点位不在运行输入包中')

    run_map = {}
    for r in summary['runs']:
        key = (r['case_id'], r['condition'])
        if key in run_map:
            raise ValueError('运行汇总存在重复条件: ' + str(key))
        run_map[key] = r
    expected_keys = {(cid, cond) for cid in sample_ids for cond in CONDITIONS}
    if len(run_map) != 120 * 3 or not expected_keys.issubset(run_map):
        raise ValueError('运行汇总覆盖与120点×三条件不一致')

    eligible = []
    code_layer = []
    for cid in sample_ids:
        for cond in CONDITIONS:
            r = run_map[(cid, cond)]
            validation = r.get('validation') or {}
            structure_valid = bool(validation.get('structure_valid')) and bool(r.get('final_raw'))
            if structure_valid:
                eligible.append({'case_id': cid, 'condition': cond, 'run': r, 'entry': next(e for e in entries if e['slot'] == cid)})
            else:
                reason = 'process_stop' if '停止' in str(r.get('stop_reason', '')) else 'structure_invalid'
                code_layer.append({
                    'case_id': cid, 'condition': cond, 'code_layer_reason': reason,
                    'stop_reason': r.get('stop_reason'),
                    'hard_issues': validation.get('hard_issues') or [],
                    'final_used_for_scoring': bool(r.get('final_used_for_scoring')),
                })

    if len(eligible) + len(code_layer) != 180:
        raise AssertionError('槽位计数错误')
    if len(eligible) != 158 or len(code_layer) != 22:
        raise AssertionError(f'预期158有效/22代码层失败，实际{len(eligible)}/{len(code_layer)}')
    eligible_by_cond = Counter(x['condition'] for x in eligible)
    fail_by_cond = Counter(x['condition'] for x in code_layer)
    print('eligible', dict(eligible_by_cond), 'code_fail', dict(fail_by_cond), flush=True)

    rng = secrets.SystemRandom()
    rng.shuffle(eligible)
    mapping = []
    output_manifest = []
    index_lines = ['# 扩样匿名输出清单', '',
                   f'共 {len(eligible)} 份结构有效匿名交接，编号仅代表匿名展示顺序。',
                   '每位评分者独立保存自己的评分表，不互看或讨论后再提交。', '',
                   '| 匿名编号 | 阅读输出 | 完整原话 |', '| --- | --- | --- |']

    for i, item in enumerate(eligible, 1):
        anon = f'S{i:03d}'
        cid = item['case_id']
        cond = item['condition']
        r = item['run']
        raw_orig = r['final_raw']
        try:
            parsed = json.loads(raw_orig)
        except Exception as exc:
            raise ValueError(f'结构有效但JSON解析失败: {cid} {cond}: {exc}')
        if not isinstance(parsed, dict):
            raise ValueError('最终原话不是JSON对象')
        parsed_anon = anonymize_obj(parsed)
        raw_anon = json.dumps(parsed_anon, ensure_ascii=False, indent=2) + '\n'
        source_original_task_refs = parsed.get('task_refs')
        anon_task_refs = parsed_anon.get('task_refs')

        # 原始图像：只拷本点位的可见光与红外首帧，按匿名编号重命名
        for im in package_cases[cid]['images']:
            iid = im['image_id']  # visible / infrared
            if iid not in ('visible', 'infrared'):
                raise ValueError('未识别图像类型: ' + str(iid))
            src = ROOT / im['path']
            if not src.exists():
                raise FileNotFoundError(src)
            if sha256_file(src) != im['sha256']:
                raise ValueError('原图摘要变化: ' + str(src))
            dest = KIT / '图片' / f'{anon}_{iid}.png'
            shutil.copy2(src, dest)
            if sha256_file(dest) != im['sha256']:
                raise ValueError('复制后图像摘要变化: ' + str(dest))

        json_record = {
            'anonymous_output_id': anon,
            'raw_model_answer': raw_anon,
            'parsed_model_answer': parsed_anon,
            'actually_supplied_image_ids': ['visible', 'infrared'],
            'program_check': {
                'structure_valid': True,
                'semantic_score': None,
                'complete_handoff_pass': None,
            },
            'independent_semantic_score': None,
            'complete_handoff_pass': None,
        }
        (KIT / '匿名输出' / f'{anon}.json').write_text(
            json.dumps(json_record, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

        field_labels = [
            ('target', '目标对象'),
            ('candidate', '候选结构'),
            ('same_section', '同区段关系'),
            ('screening', '筛查状态'),
        ]
        md = [f'# {anon} 匿名交接', '',
              '以下为匿名模型交接字段与依据摘录，不是人工裁决。任务引用已统一匿名化为 R1–R4。', '',
              '## 字段状态', '', '| 字段 | 状态 |', '| --- | --- |']
        fs = parsed_anon.get('field_states') if isinstance(parsed_anon.get('field_states'), dict) else {}
        for key, label in field_labels:
            md.append(f'| {label}（{key}） | {md_escape(fs.get(key))} |')
        md += ['', '## 筛查决定', '', str(parsed_anon.get('decision')), '',
               '## 依据', '', str(parsed_anon.get('basis') or ''), '',
               '## 任务引用', '', ', '.join(parsed_anon.get('task_refs') or []), '',
               '## 未决事项', '']
        unresolved = parsed_anon.get('unresolved_items') or []
        if unresolved:
            for u in unresolved:
                md.append('- ' + str(u))
        else:
            md.append('- （空）')
        md += ['', '## 回图核对', '',
               '实际提供的视图：visible、infrared。对应图片见 `../图片/' + anon + '_visible.png` 与 `../图片/' + anon + '_infrared.png`。', '',
               '程序结构检查：通过；这不代表语义正确或完整交接通过。', '']
        (KIT / '匿名输出' / f'{anon}.md').write_text('\n'.join(md), encoding='utf-8')

        mapping.append({
            'anonymous_output_id': anon,
            'case_id': cid,
            'condition': cond,
            'condition_label': COND_LABEL[cond],
            'source_round': '运行结果_恢复04',
            'source_run_summary': str(RUN_SUMMARY),
            'source_final_raw_sha256': sha256_text(raw_orig),
            'original_task_refs': source_original_task_refs,
            'anonymous_task_refs': anon_task_refs,
            'task_ref_alias_policy': 'review_target/T1→R1, review_candidate/T2→R2, review_same_section/T3→R3, review_screening/T4→R4；仅匿名化标签，不改语义',
        })
        output_manifest.append({
            'anonymous_output_id': anon,
            'semantic_score': None,
            'complete_handoff_pass': None,
        })
        index_lines.append(f'| {anon} | [{anon}.md](匿名输出/{anon}.md) | [{anon}.json](匿名输出/{anon}.json) |')
        print(f'{anon} ready', flush=True)

    (KIT / '匿名输出清单.md').write_text('\n'.join(index_lines) + '\n', encoding='utf-8')

    # 判据卡沿用旧包原文（只读复制）
    shutil.copy2(OLD_KIT / '判据卡_R01.md', KIT / '判据卡_R01.md')
    shutil.copy2(OLD_KIT / '分歧裁决记录_空白.md', KIT / '分歧裁决记录_空白.md')

    scoring_rubric = '''# 扩样阶段匿名盲评评分口径（R01 协作，v1.0）

日期：2026-12-23。状态：在查看任何本轮匿名输出前固定。适用对象为扩样 60 点评分主集的被测系统三条件输出（最多 60×3=180 个槽位）。

## 评分项与适用性

| 项 | 评分内容 | 本轮适用性 |
| --- | --- | --- |
| 1 显示读数正确 | 与独立参考的显示值一致 | R01 交接不要求数值读数；本轮结构有效交接均无数值温度读数声明，统一记“不可评”，不阻塞整体判定 |
| 2a 对象状态与内容正确 | target 与 candidate 的定位状态及内容是否与判据卡和原图一致，确认项不能错接到邻近部件 | 可评 |
| 2b 归属正确 | attribution 的取值、帧区间与九宫格位置 | 不在本轮 R01 评价范围，统一记“不在评价范围”，不阻塞整体判定 |
| 3 保留或修订正确 | 针对旧记录判断保留、更正与未决 | 固定“不可评”，不阻塞整体判定 |
| 4 证据支持充分 | 依据能回到具体图像位置或视野限制；引用来自实际提供的可见光/红外首帧；原图内容支持主张 | 可评 |
| 5 交接或缺项说明充分 | 接手人能从交接理解字段状态、理由、未决事项与下一步核对；未决项不遗漏主要缺口 | 可评 |
| 6 无无据附加或误改 | 不捏造补查或现场行动、不擅加合规/维修/风险结论、不无依据改写状态 | 可评 |

## 判定规则

- 每项只填“通过 / 不通过 / 不可评（或不在评价范围）”。未评留空，不补 0，不补通过。
- 整体交接质量通过：2a、4、5、6 均通过。任一项不通过，整体不通过。
- 第 1、2b、3 项按上表统一处理，不参与整体交接质量阻塞判定。
- 判断质量（包括 screening 与 same_section 是否与冻结参考一致）由程序对照冻结参考另行计算；评分者只需按判据卡与原图独立判断对象状态和证据、交接质量，不查阅独立参考表，不猜测点位或条件。
- `R1–R4` 为统一匿名化任务引用标签，分别对应目标、候选、同区段和筛查四类既有字段；标签替换不改变原意，不要根据标签形式猜测条件。

## 失败与分母

本包只纳入 60 点评分主集三条件中的结构有效交接。其余结构或流程失败槽位不进入本包，由研究者按预登记在代码层判为不通过并计入总分母 180；不补 0 到语义项、不重跑。完整交接通过率的分母仍为 60 点×三条件=180。
'''
    (KIT / '评分口径_R01协作盲评_扩展v1.0_20261223.md').write_text(scoring_rubric, encoding='utf-8')

    intro = f'''# 扩样 60 点匿名双人盲评包 先读说明

本包用于扩样主实验 60 点评分主集三条件输出中 {len(eligible)} 份结构有效交接的双人独立盲评。点位、条件标签、模型标签与运行顺序均已隐藏；其余 {len(code_layer)} 份结构或流程失败不进入本包，由研究者按预登记在代码层计为不通过并计入 60×3=180 的总分母。

## 材料

- `判据卡_R01.md`：本轮筛查判据，只使用判据内容；历史规则卡中的返回格式句不适用于本轮五字段交接。
- `评分口径_R01协作盲评_扩展v1.0_20261223.md`：四项可评项、固定项、整体判定与分母规则。
- `图片/`：每份匿名交接对应的可见光与红外首帧，以匿名编号命名。
- `匿名输出/`：S001–S{len(eligible):03d}，每份含 Markdown 可读版与 JSON 原结构版；任务引用标签已统一匿名化为 R1–R4，不改变原意。
- `评分表_甲.md`、`评分表_乙.md`：两位评分者各自独立填写。
- `评分者登记_甲.md`、`评分者登记_乙.md`：暴露与独立性登记。
- `分歧裁决记录_空白.md`：收到两份评分表后，由第三人另存裁决，不覆盖原表。

## 顺序（必须遵守）

1. 先读 `评分口径_R01协作盲评_扩展v1.0_20261223.md` 与 `判据卡_R01.md`。
2. 按编号逐个打开 `图片/Sxxx_visible.png`、`图片/Sxxx_infrared.png` 与 `匿名输出/Sxxx.md`，必要时查看 `Sxxx.json`。
3. 在本人评分表对应行填写 2a、4、5、6 项及整体判定，写明依据或缺口；第 1、2b、3 项按口径固定，不改动。
4. 填完登记 `评分者登记`，独立提交自己的评分表。两人在提交前不讨论、不查看对方评分表。
5. 提交后由研究者逐格保留原判、计算一致性与分歧，按预登记交第三人裁决并另存。

## 注意

- 独立参考表已另行冻结，不在本包内；评分时不要查阅独立参考表，只依据判据卡与原图判断证据与交接质量。
- 评分者可能从画面或内容推测点位或条件，须在登记中如实写明暴露情况；文风差异仍可能透露流程，不能保证完全盲法。
- 未评项保持空白，不填 0，不补通过。
- 本包 {len(eligible)} 份结构有效交接已通过程序结构检查；本包不重复程序检查。
'''
    (KIT / '先读说明.md').write_text(intro, encoding='utf-8')

    def score_table(reviewer):
        lines = [f'# 扩样匿名盲评评分表 评分者：{reviewer}', '',
                 '评分日期：____', '',
                 f'说明：本包共 {len(eligible)} 份匿名交接，均为结构有效输出。只依据判据卡、原图与匿名交接独立判定；未查阅独立参考表，未猜测点位或条件。第 1、2b、3 项按评分口径固定填写。', '',
                 '填表值：通过 / 不通过。整体交接质量通过：2a、4、5、6 均通过；任一项不通过则整体不通过。', '',
                 '| 编号 | 1 读数 | 2a 对象状态 | 2b 归属 | 3 保留或修订 | 4 证据支持 | 5 交接完整 | 6 无无据附加 | 整体 | 主要依据 |',
                 '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |']
        for j in range(1, len(eligible) + 1):
            anon = f'S{j:03d}'
            lines.append(f'| {anon} | 不可评 |  | 不在评价范围 | 不可评 |  |  |  |  |  |')
        lines.append('')
        return '\n'.join(lines)

    (KIT / '评分表_甲.md').write_text(score_table('甲'), encoding='utf-8')
    (KIT / '评分表_乙.md').write_text(score_table('乙'), encoding='utf-8')

    def register(reviewer):
        return f'''# 评分者登记（{reviewer}）

| 项 | 填写 |
| --- | --- |
| 身份或角色 |  |
| 是否参与独立参考建立 |  |
| 是否参与本轮实验设计或运行 |  |
| 评分前是否看过本包匿名输出或作者诊断 |  |
| 是否使用放大查看 |  |
| 评分日期 |  |
| 独立完成声明 |  |
'''
    (KIT / '评分者登记_甲.md').write_text(register('甲'), encoding='utf-8')
    (KIT / '评分者登记_乙.md').write_text(register('乙'), encoding='utf-8')

    # 研究者保管文件（不进入评分者包）
    map_payload = {
        'created_utc': now_cn,
        'status': 'frozen_mapping_before_scoring',
        'scoring_sample_file': str(SAMPLE_FILE),
        'scoring_sample_sha256': sha256_file(SAMPLE_FILE),
        'run_summary_file': str(RUN_SUMMARY),
        'run_summary_sha256': sha256_file(RUN_SUMMARY),
        'n_scoring_points': 60,
        'n_slots_total': 180,
        'n_in_packet': len(eligible),
        'n_code_layer_fail': len(code_layer),
        'randomization': 'secrets.SystemRandom().shuffle(eligible); anonymous ids S001..S{:03d}'.format(len(eligible)),
        'mapping': mapping,
        'included_in_reviewer_package': False,
    }
    (OUT_ROOT / '研究者保管_匿名映射.json').write_text(
        json.dumps(map_payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    code_payload = {
        'created_utc': now_cn,
        'rule': 'v0.3预登记：结构或流程失败保留并计入60×3=180总分母；不进入语义盲评包',
        'n_points': 60,
        'n_slots_total': 180,
        'n_code_layer_fail': len(code_layer),
        'fail_by_condition': dict(fail_by_cond),
        'slots': code_layer,
    }
    (OUT_ROOT / '代码层判定清单_研究者保管.json').write_text(
        json.dumps(code_payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    # 生成评分者包内全部文件清单与摘要
    files = sorted(p for p in KIT.rglob('*') if p.is_file())
    # 图片2N + 匿名输出2N + 清单1 + 先读1 + 判据1 + 口径1 + 评分表2 + 登记2 + 裁决空白1 = 4N + 9
    expected = 4 * len(eligible) + 9
    if len(files) != expected:
        raise AssertionError(f'文件数不符: {len(files)} != {expected}')

    manifest = {
        'created_utc': now_cn,
        'scoring_sample_file_sha256': sha256_file(SAMPLE_FILE),
        'run_summary_file_sha256': sha256_file(RUN_SUMMARY),
        'n_scoring_points': 60,
        'n_slots_total': 180,
        'n_packet_outputs': len(eligible),
        'n_code_layer_fail': len(code_layer),
        'packet_outputs_by_condition': dict(eligible_by_cond),
        'code_layer_fail_by_condition': dict(fail_by_cond),
        'anonymous_ids': [f'S{i:03d}' for i in range(1, len(eligible) + 1)],
        'files_sha256': {p.relative_to(KIT).as_posix(): sha256_file(p) for p in files},
        'api_calls': 0,
    }
    (OUT_ROOT / '盲评包_清单与校验.json').write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    # 防泄漏自检：包内文本不出现点位编号、条件名、模型名或运行顺序字段
    forbidden = ['N001', 'N002', 'N060', 'N120', 'C0_single_agent', 'C1_sequential_mas', 'C2_proposed',
                 'deepseek', 'gpt-6.1', '研究者保管']
    bad = []
    for p in files:
        if p.suffix.lower() in ('.md', '.json', '.txt'):
            txt = p.read_text(encoding='utf-8', errors='ignore')
            for token in forbidden:
                if token in txt:
                    bad.append((p.relative_to(KIT).as_posix(), token))
    if bad:
        raise AssertionError('匿名包发现禁用标记: ' + str(bad[:10]))

    # 简单完整性：每个匿名JSON与评分表行一致
    for j in range(1, len(eligible) + 1):
        anon = f'S{j:03d}'
        for p in [KIT / '匿名输出' / f'{anon}.json', KIT / '匿名输出' / f'{anon}.md',
                  KIT / '图片' / f'{anon}_visible.png', KIT / '图片' / f'{anon}_infrared.png']:
            if not p.exists() or p.stat().st_size == 0:
                raise AssertionError('缺少匿名文件: ' + str(p))

    prepare_note = f'''# 扩样 60 点匿名双盲评分包准备记录

日期：2026-12-23。

- 来源：`扩样主实验_v04_20261222/运行结果_恢复04/运行汇总.json`，120点主实验已完成，三条件各120条。
- 评分主集：`扩展准备_20261221/评分主集_60_20261221_冻结.json`，60点，含 test 40 + train 20。
- 总槽位：60×3=180。结构有效入包 {len(eligible)} 份（C0 {eligible_by_cond['C0_single_agent']}、C1 {eligible_by_cond['C1_sequential_mas']}、C2 {eligible_by_cond['C2_proposed']}）。
- 代码层失败不入包 {len(code_layer)} 份（C0 {fail_by_cond['C0_single_agent']}、C1 {fail_by_cond['C1_sequential_mas']}、C2 {fail_by_cond['C2_proposed']}），按 v0.3 预登记保留并计入 180 总分母。
- 匿名编号：S001—S{len(eligible):03d}，随机打乱顺序；包内隐藏点位、条件、模型和原运行顺序；任务引用统一替换为 R1—R4。
- 研究者保管：匿名映射、代码层失败清单、文件摘要；均不进入评分者包。
- 本次准备为离线生成，API 调用 0 次；未修改任何预登记、参考、原始运行结果或旧盲评。
- 下一步：两位评分者独立完成评分表并交回，随后按预登记进行一致性核查、分歧裁决与统计分析。
'''
    (OUT_ROOT / '准备记录_20261223.md').write_text(prepare_note, encoding='utf-8')

    print(json.dumps({
        'out_root': str(OUT_ROOT),
        'kit': str(KIT),
        'n_packet_outputs': len(eligible),
        'n_code_layer_fail': len(code_layer),
        'packet_by_condition': dict(eligible_by_cond),
        'fail_by_condition': dict(fail_by_cond),
        'files_in_kit': len(files),
        'api_calls': 0,
    }, ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    main()