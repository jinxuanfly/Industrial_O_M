"""跨模型复现 RQ2 三条件运行器 v0.3 恢复01（gpt-6.1-sol，40个冻结test点位：N001—N040）。

复用运行结果中的40个共享观察和41个非致命条件槽位；N014 C2因transport_error停止，原轮记录保留；
本恢复轮从N014 C2重做该条件后继续，累计调用仍计入400次总上限，无自动重试。
仅将HTTP客户端读取等待从240秒提高到600秒以降低长时间推理被误判超时的概率，不改请求内容、模型、判据或条件。"""
import time
from copy import deepcopy
from datetime import datetime, timezone
import json
import re
from pathlib import Path

import 巡检修正版_v0_3 as core
import 巡检交接前检查_v0_3_1 as precheck
import 巡检条款协作开发运行 as old

base = old.base
legacy = core.legacy
ROOT = base.PROJECT
STAGE = ROOT / '实验/Q1候选普查_20261202/跨模型运行_v03_20261223'
PREVIOUS_ROUNDS = []
PREP = ROOT / '实验/Q1候选普查_20261202/扩展准备_20261221'
PREREG = PREP / '扩样预登记_v0.3_20261222_冻结.json'
SAMPLE_DIR = PREP
SAMPLE_FILE = PREP / '扩样主样本_120_20261221_冻结.json'
SUBSET_FILE = ROOT / '实验/Q1候选普查_20261202/跨模型准备_20261223/跨模型复现子集_40_20261223_冻结.json'
GPT_CONFIG = ROOT / '代码/巡检Gpt61配置.py'
REF_DIR = PREP / '扩展参考准备_20261221'
REF_CONSENSUS = PREP / '参考共识_60_20261222_冻结.json'
FRAME_DIR = PREP / '扩展参考准备_20261221'
SOURCE_PACKAGE = old.STAGE / '仅原图与规则.json'
EXPECTED_RETURNED = 'gpt-6.1-sol'
MODEL_REQUESTED = 'gpt-6.1-sol'
REASONING_EFFORT = 'medium'
TASK_REFS = ['review_target', 'review_candidate', 'review_same_section', 'review_screening']
CONDITIONS = [('C0_single_agent', 'Single-Agent'), ('C1_sequential_mas', 'Sequential-MAS'),
              ('C2_proposed', 'Proposed Collaboration')]


def gpt_config():
    txt = GPT_CONFIG.read_text(encoding='utf-8')
    def grab(name):
        m = re.search(r'^' + name + r'\s*=\s*["\']([^"\']+)["\']', txt, re.M)
        if not m:
            raise ValueError('缺少GPT配置: ' + name)
        return m.group(1)
    return {'api_key': grab('API_KEY'), 'api_url': grab('API_URL'), 'model': grab('MODEL_ID')}


def save(path, obj):
    with Path(path).open('x', encoding='utf-8') as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2)
        handle.write('\n')


def hashes():
    mods = (core, core.legacy, core.legacy.evidence, core.legacy.evidence.shared, precheck, old, base)
    result = {base.rel(Path(m.__file__)): base.sha(Path(m.__file__)) for m in mods}
    result[base.rel(Path(__file__))] = base.sha(Path(__file__))
    return result


def build_package():
    frames = base.read(FRAME_DIR / '首帧抽取登记.json')
    subset = base.read(SUBSET_FILE)
    old_package = base.read(SOURCE_PACKAGE)
    if subset.get('status') != 'frozen' or len(subset.get('entries', [])) != 40:
        raise ValueError('跨模型40点冻结子集校验失败')
    slots = [c['slot'] for c in subset['entries']]
    if slots != [f'N{i:03d}' for i in range(1, 41)]:
        raise ValueError('跨模型子集不是N001—N040')
    frame_map = {c['slot']: c for c in frames['cases']}
    if any(slot not in frame_map for slot in slots):
        raise ValueError('跨模型子集点位不在首帧登记中')
    if frames.get('n_cases') != 120:
        raise ValueError('首帧登记不是120点')
    cases = []
    for slot in slots:
        row = frame_map[slot]
        images = []
        for iid in ('visible', 'infrared'):
            meta = row['images'][iid]
            rel = base.rel(FRAME_DIR / meta['image'])
            if base.sha(ROOT / rel) != meta['image_sha256']:
                raise ValueError('首帧摘要变化: ' + row['slot'] + ' ' + iid)
            images.append({'image_id': iid, 'path': rel, 'size': [meta['width'], meta['height']],
                           'sha256': meta['image_sha256'], 'source_video': meta['source_video'],
                           'source_video_sha256': meta['source_video_sha256'], 'frame_index': meta['frame_index']})
        cases.append({'id': slot, 'images': images, 'records': {}})
    return {'version': legacy.evidence.VERSION, 'development_only': False,
            'rule_card': deepcopy(old_package['rule_card']),
            'frame_policy': old_package['frame_policy'],
            'human_reference_included': False, 'cases': cases}


def verify_references(prereg):
    ff = prereg['sample_frame']['frozen_files']
    pairs = [(ff['frozen_json']['file'], ff['frozen_json']['sha256']),
             (ff['frozen_csv']['file'], ff['frozen_csv']['sha256']),
             (ff['freeze_record']['file'], ff['freeze_record']['sha256'])]
    for name, checksum in pairs:
        if base.sha(SAMPLE_DIR / name) != checksum:
            raise ValueError('冻结样本文件变化: ' + name)
    cf = prereg['reference_plan']['consensus_files']
    for key in ('json', 'csv'):
        if base.sha(PREP / cf[key]['file']) != cf[key]['sha256']:
            raise ValueError('冻结参考共识变化: ' + cf[key]['file'])


def prereg_data():
    prereg = base.read(PREREG)
    if prereg.get('status') != 'frozen' or prereg.get('registration_id') != 'stage4-expansion-prereg-v0.3-20261222':
        raise ValueError('预登记不是已冻结 v0.3')
    verify_references(prereg)
    return prereg


def prepare():
    if STAGE.exists():
        raise FileExistsError('本版运行目录已存在，不覆盖')
    prereg = prereg_data()
    package = build_package()
    gpt = gpt_config()
    if gpt['model'] != MODEL_REQUESTED:
        raise ValueError('GPT配置模型名不一致')
    STAGE.mkdir(parents=True)
    save(STAGE / '输入包_仅原图与规则.json', package)
    settings = {
        'runner_version': 'cross-model-gpt61-runner-v0.3-20261223',
        'created_utc': datetime.now(timezone.utc).isoformat(),
        'prereg_path': base.rel(PREREG), 'prereg_sha256': base.sha(PREREG),
        'previous_rounds': [],
        'previous_round_summaries_sha256': {},
        'scope': '跨模型复现RQ2，40个冻结test点位（N001—N040），三条件同图同判据同已有判断；GPT自己生成共同视觉观察，不接收deepseek共同观察',
        'order': [cid for cid in CONDITIONS],
        'sample_n': 40,
        'model_requested': MODEL_REQUESTED, 'expected_returned_model': EXPECTED_RETURNED,
        'provider': 'Konjac OpenAI-compatible chat completions',
        'provider_url': gpt['api_url'],
        'temperature': 'omitted', 'reasoning': {'effort': REASONING_EFFORT},
        'thinking': 'omitted', 'stream': False,
        'max_tokens_each_call': core.POLICY['output_token_limit_each_call'],
        'max_total_new_calls': 400, 'shared_observation_calls': 40,
        'condition_call_limits': {'C0_single_agent': 1, 'C1_sequential_mas': 2, 'C2_proposed': 6},
        'task_refs_flat': TASK_REFS,
        'input_package_sha256': base.sha(STAGE / '输入包_仅原图与规则.json'),
        'reference_consensus_sha256': {k: v['sha256'] for k, v in prereg['reference_plan']['consensus_files'].items()},
        'sample_file_sha256': SAMPLE_FILE.name + ':' + base.sha(SAMPLE_FILE),
        'cross_model_subset_file': base.rel(SUBSET_FILE) + ':' + base.sha(SUBSET_FILE),
        'frame_registration_sha256': base.sha(FRAME_DIR / '首帧抽取登记.json'),
        'code_sha256': hashes(),
        'cost_note': 'GPT按Konjac实际计费；不套用deepseek费率表，actual_charge保持null直到按账单核对',
        'human_reference_in_model_input': False, 'automatic_retries': 0,
        'error_policy': '传输、协议、鉴权或模型名变化停止整轮；模型正文格式失败停止当前点位当前条件；均不重试',
        'actual_charge': None, 'semantic_score': None,
    }
    save(STAGE / '事前设置.json', settings)
    print(json.dumps({'prepared': True, 'new_API_calls': 0, 'max_future_calls': 400,
                      'cases': 40, 'conditions': [c[0] for c in CONDITIONS],
                      'input_package_sha256': settings['input_package_sha256']}, ensure_ascii=False))


def check():
    settings = base.read(STAGE / '事前设置.json')
    # 续跑脚本本身另存为新文件；只校验原事前设置中除原运行器外的模块与所有冻结文件不变。
    for relative, checksum in settings['code_sha256'].items():
        if Path(relative).name == '扩样三条件运行器_20261222.py':
            continue
        if base.sha(ROOT / relative) != checksum:
            raise ValueError('代码变化，不沿用本版: ' + relative)
    if settings['prereg_sha256'] != base.sha(PREREG):
        raise ValueError('预登记文件变化')
    if settings['input_package_sha256'] != base.sha(STAGE / '输入包_仅原图与规则.json'):
        raise ValueError('输入包变化')
    if settings['cross_model_subset_file'] != base.rel(SUBSET_FILE) + ':' + base.sha(SUBSET_FILE):
        raise ValueError('跨模型40点子集文件变化')
    prereg = prereg_data()
    if build_package() != base.read(STAGE / '输入包_仅原图与规则.json'):
        raise ValueError('输入包无法从冻结来源重现')
    return settings


def evaluate_flat(raw, finish_reason, task_refs):
    out = {'transport_complete': finish_reason == 'stop', 'structure_valid': False,
           'hard_issues': [], 'presentation_warnings': [], 'semantic_score': None,
           'complete_handoff_pass': None}
    if finish_reason != 'stop':
        out['hard_issues'].append('非正常结束，不修补片段')
        return out
    try:
        obj = core.strict_loads(raw)
    except (ValueError, TypeError):
        out['hard_issues'].append('模型正文不是合法且无重复键的JSON')
        return out
    required = {'field_states', 'decision', 'basis', 'task_refs', 'unresolved_items'}
    if not isinstance(obj, dict) or set(obj) != required:
        out['hard_issues'].append('顶层字段无效')
        return out
    states = obj['field_states']
    if not isinstance(states, dict) or set(states) != set(legacy.FIELDS):
        out['hard_issues'].append('字段状态集合无效')
        states = {}
    else:
        for field in legacy.FIELDS:
            if not isinstance(states.get(field), str) or states[field] not in legacy.STATES[field]:
                out['hard_issues'].append('字段状态无效: ' + field)
    if obj['decision'] not in legacy.STATES['screening']:
        out['hard_issues'].append('筛查状态无效')
    if not out['hard_issues']:
        expected = legacy.screening_from_reported_states(states)
        if states.get('screening') != expected or obj['decision'] != expected:
            out['hard_issues'].append('筛查门槛与声明不一致')
    if not isinstance(obj['basis'], str) or not obj['basis'].strip():
        out['hard_issues'].append('缺少依据')
    elif len(obj['basis']) > 600:
        out['presentation_warnings'].append('依据超过建议600字符')
    gaps = obj['unresolved_items']
    if not isinstance(gaps, list) or any(not isinstance(g, str) or not g.strip() for g in gaps):
        out['hard_issues'].append('未决项格式无效')
    refs = obj['task_refs']
    if not isinstance(refs, list) or len(refs) != len(set(refs)) or set(refs) != set(task_refs):
        out['hard_issues'].append('任务引用重复、不全或未登记')
    out['structure_valid'] = not out['hard_issues']
    return out


def run_recovery01():
    settings = check()
    main_result = STAGE / '运行结果'
    folder = STAGE / '运行结果_恢复01'
    if not main_result.exists():
        raise FileNotFoundError('原跨模型运行结果目录不存在')
    if folder.exists():
        raise FileExistsError('恢复01结果目录已存在，不覆盖')
    import shutil
    folder.mkdir(parents=True)
    for name in ('事前设置.json', '输入包_仅原图与规则.json'):
        (folder / name).write_bytes((STAGE / name).read_bytes())
    shutil.copyfile(Path(__file__), folder / Path(__file__).name)
    for f in main_result.glob('*.py'):
        if f.name != Path(__file__).name:
            shutil.copyfile(f, folder / f.name)
    prev = base.read(main_result / '运行汇总.json')
    kept_runs = [r for r in prev['runs'] if not r.get('fatal')]
    summary = dict(prev)
    summary['runs'] = kept_runs
    summary['fatal'] = False
    summary['script_completed'] = False
    summary['round'] = 'cross_model_gpt_v0.3_recovery01'
    summary['recovery_log'] = list(summary.get('recovery_log', []))
    summary['recovery_log'].append({
        'round': '恢复01', 'resumed_utc': datetime.now(timezone.utc).isoformat(),
        'prior_round': base.rel(main_result),
        'prior_total_calls': len(prev.get('calls', [])),
        'kept_runs': len(kept_runs),
        'dropped_fatal_runs': [{'case_id': r.get('case_id'), 'condition': r.get('condition'), 'stop_reason': r.get('stop_reason')}
                               for r in prev['runs'] if r.get('fatal')],
        'note': '原轮在N014 C2_proposed初始协调调用遇transport_error读取超时按预登记停止；恢复01复用全部40个共享观察及41条非致命条件结果，原轮失败记录与目录保留在运行结果；从N014 C2重做该条件后继续。HTTP读取等待从240秒提高到600秒，仅传输等待参数变化。'})
    shutil.copytree(main_result / '共享观察', folder / '共享观察')
    for r in kept_runs:
        rel = Path('条件运行') / (r['case_id'] + '_' + r['condition'])
        if not (main_result / rel / '条件汇总.json').exists():
            raise FileNotFoundError('缺少已完成条件汇总: ' + str(main_result / rel))
        shutil.copytree(main_result / rel, folder / rel)
    if (main_result / '中断留存').exists():
        shutil.copytree(main_result / '中断留存', folder / '中断留存')
    gpt = gpt_config()
    if gpt['model'] != settings['model_requested']:
        raise ValueError('GPT配置模型与事前设置不一致')
    package = base.read(STAGE / '输入包_仅原图与规则.json')
    last_journal = [0.0]

    def journal(force=False):
        now = time.time()
        if not force and now - last_journal[0] < 20:
            return
        (folder / '运行汇总.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n',
                                               encoding='utf-8')
        last_journal[0] = now

    journal(force=True)
    rule_card = package['rule_card']

    def invoke(local, label, context, images, role, phase, dispatch_id=None, budget=None):
        if len(summary['calls']) >= settings['max_total_new_calls']:
            raise ValueError('已达本版合计上限%s次新请求，停止且不重置预算' % settings['max_total_new_calls'])
        payload, metadata = core.prepare_request(
            context, images, role,
            {'model_requested': settings['model_requested'],
             'expected_returned_model': settings['expected_returned_model']},
            source_kinds=['public_original', 'registered_criterion', 'real_model_call'],
            phase=phase, dispatch_id=dispatch_id)
        # 仅改提供方协议参数：GPT不使用deepseek的temperature/thinking，加入reasoning.effort与stream=False。
        payload.pop('temperature', None)
        payload.pop('thinking', None)
        payload['model'] = settings['model_requested']
        payload['reasoning'] = {'effort': settings['reasoning']['effort']}
        payload['stream'] = False
        payload['max_tokens'] = settings['max_tokens_each_call']
        metadata['provider'] = settings['provider']
        metadata['provider_url'] = settings['provider_url']
        metadata['model_params'] = {'temperature': 'omitted',
                                    'reasoning': {'effort': settings['reasoning']['effort']},
                                    'stream': False, 'max_tokens': settings['max_tokens_each_call']}
        metadata['system_prompt'] = payload['messages'][0]['content']
        try:
            record = core.safe_invoke(local, label, payload, metadata,
                                      lambda body: base.api_request(gpt['api_url'], gpt['api_key'], body, timeout=600),
                                      settings['expected_returned_model'], budget=budget)
        except core.FatalResponseError as exc:
            record = exc.record
            summary['calls'].append(record)
            journal(force=True)
            raise
        summary['calls'].append({k: v for k, v in record.items() if k not in ('raw', 'parsed')})
        journal()
        print(json.dumps({'call': len(summary['calls']), 'case': context.get('case_id'), 'role': role,
                          'phase': phase, 'category': record['category']}, ensure_ascii=False), flush=True)
        if record['category'] != 'ok':
            raise ValueError('模型正文格式失败，不重试: ' + record['category'])
        return record

    # 第一阶段：共享共同观察，每点位1次，作为三条件共同的“已有判断”。
    common_by_case = {}
    format_fail_streak = 0
    for case in package['cases']:
        cid = case['id']
        if summary['shared_observations'].get(cid, {}).get('status') == 'ok':
            common_by_case[cid] = old.common_context(summary['shared_observations'][cid])
            continue
        if cid in summary['shared_observations']:
            raise ValueError('已有失败共享观察，按预登记不自动重跑: ' + cid)
        local = folder / '共享观察' / cid
        if local.exists():
            raise FileExistsError('共享观察目录已存在但没有完成记录，不覆盖: ' + str(local))
        local.mkdir(parents=True)
        budget = core.BranchCallBudget()
        context = {'case_id': cid, 'version': legacy.VERSION, 'historical_rule': rule_card,
                   'initial_schema': old.INITIAL_SCHEMA,
                   'output_format_override': 'The output-format sentence inside historical_rule.text is superseded. Ignore any request there to return keys evidence, same_visible_section, critical_gap or next_check. Output format is governed only by initial_schema and the instruction below.',
                   'instruction': 'Inspect the original visible and infrared images directly. Apply the substantive criteria in historical_rule, but IGNORE the output-format sentence embedded in historical_rule.text. Return exactly one JSON object whose top-level keys are target, candidate, same_section, protective_function, decision, unresolved_items. Each of target, candidate and same_section must be an object with state, basis and a nonempty citations list of {image_id, location}. protective_function must be an object with state and basis. decision must be ready_for_clause_review or insufficient_evidence. unresolved_items must be a JSON list of strings. Do not output keys type, evidence, same_visible_section, critical_gap, next_check, or any wrapper. Locate a belt OR an idler for target. Protective function is not an additional screening gate. Do not infer temperatures, risk, material or repair action from palette brightness.'}
        row = {'case_id': cid, 'status': 'failed', 'structural_issues': [], 'raw': None,
               'parsed': None, 'response_file': None, 'returned_model': None, 'usage': None}
        try:
            record = invoke(local, '01_common_observation', context, case['images'],
                            'visual_evidence_collector', 'initial_review', budget=budget)
            issues = old.initial_issues(record['parsed'])
            row.update(raw=record['raw'], parsed=record['parsed'], response_file=record['response_file'],
                       returned_model=record['returned_model'], usage=record.get('usage'),
                       structural_issues=issues, status='ok' if not issues else 'failed')
            if not issues:
                common_by_case[cid] = old.common_context(row)
        except core.FatalResponseError as exc:
            row['structural_issues'].append(str(exc))
            summary['fatal'] = True
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            row['structural_issues'].append(str(exc))
        summary['shared_observations'][cid] = row
        journal()
        if summary['fatal']:
            print(json.dumps({'stopped': True, 'fatal': True, 'case': cid, 'calls': len(summary['calls']),
                              'reason': row['structural_issues']}, ensure_ascii=False), flush=True)
            return
        format_fail_streak = format_fail_streak + 1 if row['status'] != 'ok' else 0
        if format_fail_streak >= 3:
            summary['fatal'] = True
            summary['format_safety_abort'] = {'case': cid, 'calls': len(summary['calls']),
                                              'reason': '前3个点位共享观察全部结构失败，停止整轮'}
            journal()
            print(json.dumps({'stopped': True, 'fatal': True, 'case': cid, 'calls': len(summary['calls']),
                              'reason': summary['format_safety_abort']['reason']}, ensure_ascii=False), flush=True)
            return

    def run_condition(cid, cond_id, case, common):
        local = folder / '条件运行' / (cid + '_' + cond_id)
        local.mkdir(parents=True)
        budget = core.BranchCallBudget()
        calls, final, validation, stop, fatal = [], None, None, None, False
        extra, pre_handoff_check = {}, None

        def local_invoke(context, images, role, phase, dispatch_id=None):
            if len(calls) >= settings['condition_call_limits'][cond_id]:
                raise ValueError('已达当前条件下单点位调用上限')
            label = str(len(calls) + 1).zfill(2) + '_' + phase
            record = invoke(local, label, context, images, role, phase, dispatch_id=dispatch_id, budget=budget)
            calls.append(record)
            return record

        try:
            if cond_id == 'C0_single_agent':
                context = {'case_id': cid, 'version': core.VERSION, 'historical_rule': rule_card,
                           'criteria': deepcopy(legacy.CRITERIA), 'common_observation': common,
                           'final_schema': deepcopy(old.FINAL_SCHEMA), 'expected_task_refs': TASK_REFS,
                           'instruction': 'Act as a single reviewer. Receive all materials directly: both original images, historical R01 rule, and the existing common observation. Check whether the materials support each existing claim; you may retain, qualify, or replace a claim only with visual basis. Return only the final handoff JSON with exact top-level field_states, decision, basis, task_refs, unresolved_items. task_refs must be exactly ' + ', '.join(TASK_REFS) + '. Use exact enum values. Each unresolved item is a nonempty string giving a concrete gap and next check. Do not claim any additional image was acquired or any on-site action performed.'}
                final = local_invoke(context, case['images'], 'single_reviewer', 'initial_review')
                validation = evaluate_flat(final['raw'], final['finish_reason'], TASK_REFS)
                stop = '调用完成；结构可核对，语义待评' if not validation['hard_issues'] else '结构有硬错误，原话保留'
            elif cond_id == 'C1_sequential_mas':
                note_context = {'case_id': cid, 'version': core.VERSION, 'historical_rule': rule_card,
                                'common_observation': common,
                                'note_schema': {'note': 'free-text natural-language evidence notes',
                                                'citations': [{'image_id': 'visible|infrared',
                                                               'location': 'specific visible location or coverage limitation'}]},
                                'instruction': 'Act as an evidence observer. Inspect both original images and the existing common observation. Write natural-language review notes: what is visible where, which existing claims are supported or doubtful, and what gaps remain. Do not output final field_states or a final screening decision; another role will review and decide. Return only JSON with note and citations.'}
                note = local_invoke(note_context, case['images'], 'sequential_note_taker', 'initial_review')
                extra['note_raw'] = note['raw']
                extra['note_parsed'] = note['parsed']
                review_context = {'case_id': cid, 'version': core.VERSION, 'historical_rule': rule_card,
                                  'criteria': deepcopy(legacy.CRITERIA), 'common_observation': common,
                                  'previous_note': note['parsed'],
                                  'final_schema': deepcopy(old.FINAL_SCHEMA), 'expected_task_refs': TASK_REFS,
                                  'instruction': 'Act as the sequential reviewer. Read the previous observer note, inspect the same two original images, and produce the final review handoff. You may retain, qualify, or replace an existing claim only with visual basis. Return only top-level final JSON with field_states, decision, basis, task_refs, unresolved_items. task_refs must be exactly ' + ', '.join(TASK_REFS) + '. Use exact enum values. Each unresolved item is a nonempty string giving a concrete gap and next check. Do not claim a new image or unperformed on-site action.'}
                final = local_invoke(review_context, case['images'], 'sequential_reviewer', 'handoff')
                validation = evaluate_flat(final['raw'], final['finish_reason'], TASK_REFS)
                stop = '调用完成；结构可核对，语义待评' if not validation['hard_issues'] else '结构有硬错误，原话保留'
            else:
                w = core.CorrectedWorkflow(package, cid, 'roles')
                context = w.planning_context()
                context['common_observation'] = common
                context['instruction'] += ' Return exactly a top-level tasks array and batch_plan array. Do not echo input or wrap the result in plan_schema. Use exact enum values, not strings containing alternative options.'
                initial = local_invoke(context, w.service.cases[cid]['images'], 'review_coordinator', 'initial_review')
                w.set_plan(initial['parsed'], origin='model_coordinator')
                while w.next_batch() and len(w.dispatches) < 4:
                    dispatch = w.prepare_dispatch(w.next_batch())
                    did = dispatch['dispatch_id']
                    dispatch['context']['common_observation'] = common
                    dispatch['context']['instruction'] += ' Review each assigned common source field against the images. retain keeps its exact state; qualify explicitly limits or revises it with a reason. return requires a concrete recheck question; hold leaves it unresolved. Reply only with top-level reviews; no wrapper or input echo.'
                    w.dispatches[did]['context_sha256'] = core.digest_object(dispatch['context'])
                    answer = local_invoke(dispatch['context'], dispatch['images'],
                                          w.dispatches[did]['role'], 'verification', dispatch_id=did)
                    w.confirm_delivery(did, request_file=answer['request_file'], response_file=answer['response_file'])
                    for review in answer['parsed'].get('reviews', []):
                        if isinstance(review, dict) and isinstance(review.get('task_id'), str) and review['task_id'] in w.tasks and review.get('action') == 'retain':
                            field = w.tasks[review['task_id']]['spec']['field']
                            if review.get('state') != common['claim_refs'][field]['literal_value']:
                                raise ValueError('retain改变源状态，不代改动作')
                    w.accept_reviews(did)
                ledger = w.handoff_ledger()
                check_info = precheck.require_ready_for_handoff(ledger)
                pre_handoff_check = dict(check_info or {}, passed=True)
                handoff_context = {'case_id': cid, 'version': core.VERSION, 'historical_rule': rule_card,
                                   'field_states': ledger['field_states'], 'task_ids': list(w.tasks),
                                   'unresolved_task_ids': [i['task_id'] for i in ledger['unresolved_items']],
                                   'review_records': w.reviews,
                                   'instruction': 'Return only the final JSON with exact top-level field_states, decision, basis, task_refs, unresolved_items. Copy actual task states; do not newly judge or fill missing states. Cite all task IDs. Each unresolved string starts with its task ID and colon and gives a concrete gap and next check. Prefer concise prose: basis about 600 characters and each gap about 120, but preserve material limitations. Do not echo input, reproduce reviews or wrap output in a schema. No new observations or unperformed on-site action.'}
                final = local_invoke(handoff_context, w.service.cases[cid]['images'], 'handoff_summarizer', 'handoff')
                validation = core.evaluate_handoff(final['raw'], final['finish_reason'], handoff_context)
                extra.update(events=w.events, reviews=w.reviews, task_ledger=ledger,
                             pre_handoff_check=pre_handoff_check, task_ids=list(w.tasks))
                stop = '完成调用；结构/轨迹可核对，内容待独立评价' if not validation['hard_issues'] else '交接有硬错误，原话保留'
        except core.FatalResponseError as exc:
            stop = str(exc)
            fatal = True
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            stop = '当前条件停止，不重试: ' + str(exc)
        row = {'case_id': cid, 'condition': cond_id, 'calls_used': len(calls),
               'budget_attempts': dict(budget.attempts), 'stop_reason': stop, 'fatal': fatal,
               'final_raw': final['raw'] if final else None, 'validation': validation,
               'final_used_for_scoring': bool(final and validation and validation.get('structure_valid')),
               'semantic_score': None, 'complete_handoff_pass': None, **extra}
        save(local / '条件汇总.json', row)
        return row

    completed = {(r['case_id'], r['condition']) for r in summary['runs']}
    for case in package['cases']:
        cid = case['id']
        if summary['shared_observations'].get(cid, {}).get('status') != 'ok':
            continue
        common = common_by_case[cid]
        for cond_id, _ in CONDITIONS:
            if (cid, cond_id) in completed:
                continue
            local_condition = folder / '条件运行' / (cid + '_' + cond_id)
            local_row = local_condition / '条件汇总.json'
            if local_row.exists():
                row = base.read(local_row)
                summary['runs'].append(row)
                completed.add((cid, cond_id))
                journal(force=True)
                continue
            if local_condition.exists():
                raise FileExistsError('条件目录已存在但没有条件汇总，不覆盖: ' + str(local_condition))
            row = run_condition(cid, cond_id, case, common)
            summary['runs'].append(row)
            completed.add((cid, cond_id))
            if row['fatal']:
                summary['fatal'] = True
            journal(force=True)
            if row['fatal']:
                print(json.dumps({'stopped': True, 'fatal': True, 'case': cid, 'condition': cond_id,
                                  'calls': len(summary['calls']), 'reason': row['stop_reason']}, ensure_ascii=False), flush=True)
                return
    summary['script_completed'] = True
    journal(force=True)
    print(json.dumps({'completed': True, 'calls': len(summary['calls']), 'runs': len(summary['runs']),
                      'shared_ok': sum(1 for r in summary['shared_observations'].values() if r['status'] == 'ok')},
                     ensure_ascii=False), flush=True)



if __name__ == '__main__':
    run_recovery01()
