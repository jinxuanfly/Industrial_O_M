"""核查真实IR-only开发调用，保留结构失败；不产生独立语义评分。"""
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import 巡检仅IR开发验收 as runner

base = runner.base
ROOT = runner.adapter.ROOT


def main():
    lock = runner.check_lock(); cases = {c['id']: c for c in runner.cases()}
    folders = [p for p in (runner.STAGE / '运行结果').iterdir() if p.is_dir()]
    if len(folders) != 1: raise ValueError('仅核查预登记唯一一轮，不按结果挑选')
    folder = folders[0]; run = base.read(folder / '运行汇总.json')
    before = {base.rel(p): base.sha(p) for p in folder.rglob('*') if p.is_file()}
    checks = []; rows = []

    def check(name, passed, detail=None):
        checks.append({'name': name, 'passed': bool(passed), 'detail': detail})

    check('运行顺序为冻结案例前缀', [x['case_id'] for x in run['results']] == lock['cases'][:len(run['results'])])
    check('调用数不超过三且每例不重复', len(run['results']) == run['actual_attempts'] <= 3
          and len({x['case_id'] for x in run['results']}) == len(run['results']))
    check('冻结及源清单快照一致', base.sha(folder / '设置冻结快照.json') == base.sha(runner.LOCK)
          and base.sha(folder / '取证适配冻结快照.json') == base.sha(runner.adapter.LOCK)
          and base.sha(folder / '开发样本清单快照.json') == base.sha(runner.MANIFEST))
    for answer in run['results']:
        cid = answer['case_id']; q = base.read(folder / (cid + '_请求.json'))
        payload, expected = runner.adapter.request_for(cases[cid], 'I')
        expected.pop('request_sent'); expected.pop('API_calls')
        expected.update({'dispatch': 'one_attempt_scheduled', 'delivery_state_in_transport_record': True,
                         'offline_preview_file': base.rel(runner.MANIFEST.parent / cid / 'I_未发送请求.json')})
        check(cid + '实际请求可重建且使用冻结提示', q == expected)
        check(cid + '实际供图仅IR', q['actual_scope']['input_modalities'] == ['IR']
              and all(im.get('parent_image_id', im['image_id']) == 'IR' for im in q['images']))
        check(cid + '无人工答案与旧输出', q['input_data']['old_model_opinion'] is None and q['human_reference_included'] is False
              and q['previous_model_answer_included'] is False and q['source_path_or_class_label_in_payload'] is False)
        saved = base.read(folder / (cid + '_回答.json'))
        transport = base.read(folder / (cid + '_接口原始响应.json'))
        check(cid + '原始响应回答与汇总一致', saved == answer and transport == answer['transport'])
        if transport['transport_ok']:
            response = runner.adapter.grid.diagnosis.audit.parse_json(transport['response_text'])
            check(cid + '原始内容和usage未改写', response['choices'][0]['message']['content'] == answer.get('raw') and response.get('usage') == answer.get('usage'))
        obj = answer.get('parsed'); validation = answer.get('program_validation')
        if isinstance(obj, dict) and validation is not None:
            check(cid + '解析来自原始回答', runner.adapter.grid.diagnosis.audit.parse_json(answer['raw']) == obj)
            check(cid + '初稿校验可重复', runner.adapter.validate_initial(obj, cases[cid]) == validation)
        eligible = bool(transport['transport_ok'] and not answer.get('parse_error') and (validation or {}).get('structure_valid'))
        check(cid + '结构资格无人工修补', eligible == answer['initial_structure_eligible'])
        check(cid + '未评分仍为空', answer['semantic_score'] is None)
        rows.append({'case_id': cid, 'source_answer': base.rel(folder / (cid + '_回答.json')),
                     'model_returned': answer.get('returned_model'), 'scope': answer['scope'],
                     'reading': obj.get('reading') if isinstance(obj, dict) else None,
                     'candidates': obj.get('candidates') if isinstance(obj, dict) else None,
                     'program_validation': validation, 'initial_structure_eligible': eligible,
                     'independent_semantic_score': None})
    complete_usage = bool(run['results']) and all(type((x.get('usage') or {}).get(k)) is int for x in run['results'] for k in ['prompt_tokens','completion_tokens','total_tokens'])
    summed = {k: sum(x['usage'][k] for x in run['results']) if complete_usage else None for k in ['prompt_tokens','completion_tokens','total_tokens']}
    check('usage汇总可重算不补零', summed == run['usage'] and complete_usage == run['usage_complete'])
    check('费用仍为估计不伪造实际账单', base.cost(summed, run['prices']) == run['cost'] and run['cost']['gateway_actual_charge'] is None)
    old = base.read(runner.STAGE / '旧结果保护.json')
    check('前轮真实结果未改写', all(base.sha(ROOT / x['path']) == x['sha256'] for x in old['raw_files']))
    check('核查未改写本轮原件', before == {base.rel(p): base.sha(p) for p in folder.rglob('*') if p.is_file()})
    report = {'created_utc': datetime.now(timezone.utc).isoformat(), 'API_calls_in_audit': 0,
              'actual_attempts': run['actual_attempts'], 'run_complete': run['complete'],
              'run_directory': base.rel(folder), 'all_integrity_checks_passed': all(x['passed'] for x in checks),
              'checks': checks, 'results': rows, 'usage': run['usage'], 'total_api_seconds': run['total_api_seconds'],
              'returned_model_counts': dict(Counter(x.get('returned_model') for x in run['results'])),
              'cost': run['cost'], 'initial_structure_candidates': sum(x['initial_structure_eligible'] for x in rows),
              'independent_semantic_scoring_done': False, 'full_handoff_pass_rate': None,
              'formal_candidates_used': False, 'human_reference_or_supplement_read': False,
              'raw_files': [{'path': p, 'sha256': h} for p, h in before.items()]}
    runner.adapter.save(runner.STAGE / '真实运行核查.json', report)
    print(json.dumps({k: v for k, v in report.items() if k not in ['checks','results','raw_files','cost']}, ensure_ascii=False))
    if not report['all_integrity_checks_passed']:
        print(json.dumps([x for x in checks if not x['passed']], ensure_ascii=False)); raise SystemExit(1)


if __name__ == '__main__': main()
