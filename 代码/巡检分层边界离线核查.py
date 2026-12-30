"""核查R03/C03真实分层开发轨迹；零API调用，不代替独立语义评分。"""
from pathlib import Path
from datetime import datetime, timezone
from collections import Counter
import hashlib
import json
import 巡检分层边界开发验收 as experiment

runner = experiment.runner
ROOT = runner.base.PROJECT
STAGE = experiment.STAGE
OUT = STAGE / '本地核查/真实运行核查.json'


def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    if OUT.exists():
        raise FileExistsError('核查记录已存在，不覆盖')
    lock = experiment.check_lock()
    folders = [p for p in (STAGE / '运行结果').iterdir() if p.is_dir()]
    if len(folders) != 1:
        raise ValueError('只接受冻结的唯一一轮，不按结果选轮次')
    folder = folders[0]
    run = read(folder / '运行汇总.json')
    checks, answers, rows, starts = [], [], [], {}
    before = {str(p.relative_to(ROOT)): sha(p) for p in folder.rglob('*') if p.is_file()}

    def check(name, passed, detail=None):
        checks.append({'name': name, 'passed': bool(passed), 'detail': detail})

    check('冻结四分支顺序一致', [[r['case_id'], r['method']] for r in run['results']] == lock['branch_plan'])
    check('设置契约证据快照一致', sha(folder / '设置冻结快照.json') == sha(experiment.LOCK)
          and sha(folder / 'C01设置冻结快照.json') == lock['parent_lock_sha256']
          and sha(folder / '字段契约快照.json') == lock['contract_sha256']
          and sha(folder / '共同证据包快照.json') == lock['package_sha256'])
    pre = read(STAGE / '运行前来源核查.json')
    changed = [x['path'] for x in pre['old_raw_files'] if sha(ROOT / x['path']) != x['sha256']]
    check('前轮C01原始运行未改写', not changed, {'files': len(pre['old_raw_files']), 'changed': changed})
    for row in run['results']:
        cid, method = row['case_id'], row['method']
        label = cid + '_' + method
        local = folder / label
        reqfiles, answerfiles = sorted(local.glob('*_请求.json')), sorted(local.glob('*_回答.json'))
        check(label + '实际调用数与预算一致', len(reqfiles) == len(answerfiles) == row['calls_used'] <= 3)
        store = runner.LayeredEvidence(cid, method, STAGE / '本地核查')
        actual = []
        for i, (qfile, afile) in enumerate(zip(reqfiles, answerfiles)):
            q, answer = read(qfile), read(afile)
            actual.append(answer)
            answers.append(answer)
            store.images = {im['image_id']: im for im in q['images']}
            _, rebuilt = runner.request_payload(store, q['task'], q['input_data']['own_previous_messages'], q['max_tokens'], q['role'])
            check(str(qfile.relative_to(folder)) + '请求可重建', rebuilt == q)
            check(str(qfile.relative_to(folder)) + '同契约上限无人工答案',
                  q['protocol_id'] == runner.protocol.PROTOCOL_ID and q['rule'] == runner.protocol.RULE
                  and q['max_tokens'] == lock['output_limits'][i] and q['manual_reference_included'] is False)
            check(str(afile.relative_to(folder)) + '原始响应完整',
                  answer['transport'] == read(local / afile.name.replace('_回答.json', '_接口原始响应.json')))
            check(str(qfile.relative_to(folder)) + '实际供图范围准确',
                  q['input_data']['current_reviewer_scope']['actually_supplied_image_ids'] == [im['image_id'] for im in q['images']])
            if i == 0:
                starts[(cid, method)] = {k: q['input_data'][k] for k in ['initial_model_record', 'retrieved_records', 'claim_catalog', 'historical_source_model_scopes']}
            if answer['transport']['transport_ok'] and isinstance(answer.get('parsed'), dict):
                response = runner.paired.audit.parse_json(answer['transport']['response_text'])
                content = response['choices'][0]['message']['content']
                check(str(afile.relative_to(folder)) + '解析来自原始内容',
                      content == answer['raw'] and runner.paired.audit.parse_json(content) == answer['parsed'])
        actions = [x['parsed'] for x in actual[:2] if isinstance(x.get('parsed'), dict) and x['parsed'].get('action') == 'QUERY']
        returns = [e for e in row['actual_tool_returns'] if e['origin'] == 'model_query']
        check(label + '自主查询有真实返回', len(actions) == len(returns) == row['model_query_batches']
              and all(a['request'] == b['request'] and a['question'] == b['question'] for a, b in zip(actions, returns)))
        native = actual[-1].get('parsed') if len(actual) == 3 else None
        if isinstance(native, dict) and row['program_validation'] is not None:
            check(label + '校验可重算', runner.protocol.validate_result(native, store) == row['program_validation'])
            check(label + '变化由程序派生', runner.protocol.derive_changes(native, store) == row['program_derived_changes'])
            changes = row['program_derived_changes']['comparisons']
            check(label + '旧缺失状态未编造', all(c['state_change'] == 'not_comparable' and c['before_value'] is None
                  for c in changes if c['target_field'] != '/reading/value_celsius'))
        rows.append({'case_id': cid, 'method': method, 'calls': row['calls_used'],
                     'model_query_batches': row['model_query_batches'], 'targeted_crops': row['targeted_crops'],
                     'actual_tool_returns': row['actual_tool_returns'], 'final_supplied_image_ids': list(store.images),
                     'proposed_handoff': native, 'program_validation': row['program_validation'],
                     'program_derived_changes': row['program_derived_changes'],
                     'source_answer': str(answerfiles[-1].relative_to(ROOT)) if len(actual) == 3 else None,
                     'semantic_score': None, 'complete_handoff_pass': None})
    for cid in lock['cases']:
        check(cid + '两分支共同起点与历史供图一致', starts.get((cid, 'roles')) is not None and starts.get((cid, 'roles')) == starts.get((cid, 'fixed')))
    usage = {k: sum((x.get('usage') or {}).get(k, 0) for x in answers) for k in ['prompt_tokens', 'completion_tokens', 'total_tokens']}
    check('实际调用与预算汇总一致', len(answers) == run['actual_api_calls'] <= lock['max_calls'] and usage == run['usage'])
    low = (usage['prompt_tokens'] * 1.35 + usage['completion_tokens'] * 4.05) / 1e6
    high = (usage['prompt_tokens'] * 2.7 + usage['completion_tokens'] * 8.1) / 1e6
    check('已有截图费率估计可重算', all(abs(a-b) < 1e-10 for a, b in zip([low, high], run['cost']['gateway_estimated_off_peak_to_peak'])))
    check('核查未改写原始文件', before == {str(p.relative_to(ROOT)): sha(p) for p in folder.rglob('*') if p.is_file()})
    report = {'created_utc': datetime.now(timezone.utc).isoformat(), 'kind': 'R03/C03分层开发真实运行完整性核查',
              'API_calls_in_this_audit': 0, 'run_directory': str(folder.relative_to(ROOT)),
              'all_integrity_checks_passed': all(c['passed'] for c in checks), 'checks': checks,
              'actual_API_calls': len(answers), 'run_complete': run['complete'], 'results': rows, 'usage': usage,
              'total_api_seconds': run['total_api_seconds'], 'returned_model_counts': dict(Counter(x.get('returned_model') for x in answers)),
              'cost_estimate_off_peak_to_peak': [low, high], 'actual_charge': None,
              'currency': '页面金额单位；币种与实际扣费待账单',
              'native_protocol_outputs': sum(isinstance(r['proposed_handoff'], dict) and r['proposed_handoff'].get('protocol_id') == runner.protocol.PROTOCOL_ID for r in rows),
              'program_eligible_outputs': sum(bool((r['program_validation'] or {}).get('candidate_eligible')) for r in rows),
              'semantic_scoring_done': False, 'complete_handoff_pass_rate': None, 'collaboration_benefit_estimated': False,
              'human_reference_or_supplement_answers_loaded': False, 'formal_candidates_used': False,
              'raw_files': [{'path': p, 'sha256': h} for p, h in before.items()]}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k not in ['checks', 'results', 'raw_files']}, ensure_ascii=False))
    if not report['all_integrity_checks_passed']:
        print(json.dumps([c for c in checks if not c['passed']], ensure_ascii=False))
        raise SystemExit(1)


if __name__ == '__main__':
    main()
