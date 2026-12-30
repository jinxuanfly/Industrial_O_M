"""汇总原轮与技术恢复，导出原话核对包；不调用API、不生成语义评分。"""
import hashlib
import json
from pathlib import Path
import zipfile

import 巡检H02固定持续连接恢复 as recovery

dev, base, core, ROOT = recovery.dev, recovery.base, recovery.core, recovery.ROOT
OUT = dev.STAGE/'配对接收'


def main():
    recovery.check()
    if OUT.exists(): raise FileExistsError('配对接收已有原件，不覆盖')
    original = base.read(dev.STAGE/'运行结果/运行汇总.json')
    resumed = base.read(recovery.STAGE/'运行结果/运行汇总.json')
    role = next(b for b in original['branches'] if b['method'] == 'roles')
    if not role['final_raw'] or not resumed['final_raw']:
        raise ValueError('未收齐两份真实终稿，不补造配对')
    checks = []
    def check(name, passed): checks.append({'name': name, 'passed': bool(passed)})
    rows = []
    for stage in (dev.STAGE, recovery.STAGE):
        for path in sorted((stage/'运行结果').rglob('*_请求.json')):
            req = base.read(path); stem = path.name.removesuffix('_请求.json')
            t = base.read(path.with_name(stem+'_原始响应.json'))
            parsed = core.inspect_transport(t, dev.prior.old.EXPECTED_MODEL)
            body, _ = core.prepare_request(req['context'], req['images'], req['role'],
                {'model_requested': base.DEFAULT_MODEL, 'expected_returned_model': dev.prior.old.EXPECTED_MODEL},
                source_kinds=req['source_kinds'], phase=req['phase'], dispatch_id=req['dispatch_id'])
            check(base.rel(path)+'正文可重建', core.digest_object(body) == req['serialized_request_sha256'])
            if t.get('sent_payload_file'):
                sent = ROOT/Path(t['sent_payload_file'])
                check(base.rel(path)+'实际发送一致', base.sha(sent) == t['sent_payload_sha256'] and core.digest_object(base.read(sent)) == core.digest_object(body))
            rows.append({'request_file': base.rel(path), 'request_sha256': base.sha(path),
                         'response_file': base.rel(path.with_name(stem+'_原始响应.json')),
                         'response_sha256': base.sha(path.with_name(stem+'_原始响应.json')),
                         'method': 'roles' if path.parent.name.endswith('_roles') else 'fixed',
                         'phase': req['phase'], 'usage': parsed['usage'], 'seconds': t.get('seconds'),
                         'received': parsed['raw'] is not None, 'model': parsed['returned_model'], 'category': parsed['category']})
    check('9次尝试、8份回答、1次连接失败', len(rows) == 9 and sum(r['received'] for r in rows) == 8 and sum(r['category'] == 'transport_error' for r in rows) == 1)
    check('固定失败仍计入预算', resumed['cumulative_attempts'] == 5 and resumed['budget_attempts'] == {'initial_review': 1, 'verification': 3, 'handoff': 1})
    initial_role = base.read(dev.STAGE/'运行结果/H02_roles/01_initial_review_请求.json')
    initial_fixed = base.read(dev.STAGE/'运行结果/H02_fixed/01_initial_review_请求.json')
    check('共同观察和原图池一致', initial_role['context']['common_observation'] == initial_fixed['context']['common_observation'] and initial_role['image_sha256'] == initial_fixed['image_sha256'])
    check('两份终稿结构和轨迹一致', all(b['validation']['structure_valid'] and b['validation']['trace_consistent'] for b in (role, resumed)))
    check('两份终稿独立评分空值', role['semantic_score'] is None and resumed['semantic_score'] is None)
    baseline = base.read(ROOT/'论文/实验回溯审计_20261126_核查记录.json')['source_sha256']
    check('277份历史来源不变', all(base.sha(ROOT/p) == h for p,h in baseline.items()))
    if not all(c['passed'] for c in checks): raise ValueError('接收核查失败，不导出评分或修改原件')
    OUT.mkdir(); pack = OUT/'内容核对材料'; pack.mkdir()
    labels = sorted([(hashlib.sha256(b['final_raw'].encode()).hexdigest(), method, b) for method,b in [('fixed', resumed), ('roles', role)]])
    mapping = {}; file_hashes = {}; branch_rows = []
    for label, (_, method, b) in zip(('A', 'B'), labels):
        path = pack/('交接'+label+'.json'); path.write_bytes(b['final_raw'].encode('utf-8'))
        check(label+'导出字节与原回答一致', base.sha(path) == hashlib.sha256(b['final_raw'].encode()).hexdigest())
        mapping[label] = {'method': method, 'raw_sha256': base.sha(path), 'source_summary': base.rel(recovery.STAGE/'运行结果/运行汇总.json' if method == 'fixed' else dev.STAGE/'运行结果/运行汇总.json')}
        obj = core.strict_loads(b['final_raw'])
        branch_calls = [x for x in rows if x['method'] == method]
        usage = {k: sum(c['usage'][k] for c in branch_calls if c['usage'] is not None) for k in ('prompt_tokens', 'completion_tokens', 'total_tokens')}
        branch_rows.append({'method': method, 'label': label, 'attempts': len(branch_calls),
                            'responses': sum(c['received'] for c in branch_calls), 'known_usage': usage,
                            'unknown_usage_attempts': sum(c['usage'] is None for c in branch_calls),
                            'known_cost_estimate': base.cost(usage, base.read(base.PRICES)),
                            'field_states': obj['field_states'], 'decision': obj['decision'],
                            'validation': b['validation'], 'returns_used': b['returns_used'],
                            'semantic_score': None, 'business_usefulness': None})
    packet = base.read(dev.STAGE/'输入登记.json')
    for im in packet['images_and_rule']['cases'][0]['images']:
        dest = pack/('H02_'+im['image_id']+'.png'); dest.write_bytes((ROOT/im['path']).read_bytes())
        check(dest.name+'原图摘要一致', base.sha(dest) == im['sha256'])
    dev.save(pack/'R01研究筛查卡.json', {'rule_card': packet['images_and_rule']['rule_card'], 'criteria': core.legacy.CRITERIA})
    (pack/'先读说明.md').write_text(
        '# H02交接内容核对\n\n这里包含同一开发资料的两份真实模型交接，按回答摘要排序导出A、B，隐藏方法标签；未修改模型原话。不是新样本或新增模型回答。\n\n'
        '请结合两张原图和R01研究筛查卡，核对对象定位、同区段依据、状态与文字是否一致、是否擅自增加筛查前提，以及未决项是否明确。图片中未证实的内容与实际不存在的内容需要区分；后续核查建议不表示已完成现场取证。\n\n'
        '本材料没有预填正确答案或成绩。若已有先于本次模型输出保存的独立参考，应保留其原文、分歧和暴露记录；不要为配合模型而改参考。若核对者已见这些输出或尚无对应的独立参考，应标为事后核对，不能据此宣称独立盲评。隐藏标签也不能保证猜不出流程。\n\n'
        '当前只是内容核对准备，不要求重新填写首次独立看图表，也不自动形成论文准确率或业务收益。材料、意见和参考均不得进入后续实验模型输入。方法对应表未放入本材料包。\n', encoding='utf-8')
    dev.save(OUT/'方法对应表_不放入核对包.json', mapping)
    for path in pack.iterdir(): file_hashes[path.name] = base.sha(path)
    zip_path = OUT/'H02交接内容核对材料.zip'
    with zipfile.ZipFile(zip_path, 'x', compression=zipfile.ZIP_DEFLATED) as z:
        for path in sorted(pack.iterdir()): z.write(path, '内容核对材料/'+path.name)
    with zipfile.ZipFile(zip_path) as z:
        check('核对包各文件与导出原件一致', all(hashlib.sha256(z.read('内容核对材料/'+name)).hexdigest() == h for name,h in file_hashes.items()))
        check('核对包未包含方法对应表', not any('对应表' in name for name in z.namelist()))
    known = {k: sum(r['usage'][k] for r in rows if r['usage'] is not None) for k in ('prompt_tokens', 'completion_tokens', 'total_tokens')}
    report = {'case_id': 'H02', 'development_only': True, 'checks_passed': sum(c['passed'] for c in checks),
              'checks_total': len(checks), 'checks': checks, 'attempts': len(rows), 'answers': sum(r['received'] for r in rows),
              'handoffs': 2, 'calls': rows, 'branches': branch_rows, 'known_usage_only': known,
              'unknown_usage_attempts': sum(r['usage'] is None for r in rows),
              'seconds_known_all_attempts': round(sum(r['seconds'] for r in rows if r['seconds'] is not None), 3),
              'known_cost_estimate': base.cost(known, base.read(base.PRICES)), 'actual_charge': None,
              'new_calls_during_export': 0, 'independent_semantic_scores_added': 0,
              'export_file_sha256': file_hashes, 'zip_sha256': base.sha(zip_path),
              'scope_limit': '同点位已见开发、含技术恢复且原失败消耗固定分支核验预算；只作描述性配对，不证明协作优劣或独立纠错。',
              'export_script_sha256': base.sha(Path(__file__))}
    dev.save(OUT/'配对核查与汇总.json', report)
    print(json.dumps({k: report[k] for k in ('attempts', 'answers', 'handoffs', 'checks_passed', 'checks_total', 'known_usage_only', 'seconds_known_all_attempts')}, ensure_ascii=False))


if __name__ == '__main__': main()
