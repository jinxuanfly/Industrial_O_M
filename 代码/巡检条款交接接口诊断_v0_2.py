"""交接接口修复：prepare/check离线，run最多1次真实接口诊断；不是协作效果实验。"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import 巡检条款交接契约_v0_2 as contract

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / '实验/预实验/巡检条款双图对照准备_v0.1/协作闭环开发_v0.1'
OUT = SOURCE.parent / '交接接口修复_v0.2'
VERSION = 'r01-handoff-interface-diagnostic-v0.2'


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, obj):
    with path.open('x', encoding='utf-8') as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2)
        handle.write('\n')


def build_context():
    """无损保留全部已接收核验；失败终稿和作者诊断不进入待生成上下文。"""
    summary = read(SOURCE / '运行结果/H01_fixed/分支汇总.json')
    plan = next(e['plan'] for e in summary['events'] if e['event'] == 'plan_registered')
    task_ids = [task['task_id'] for task in plan['tasks']]
    records, images, final_images, provenance = [], None, None, {}
    for call in summary['calls']:
        request_path, response_path = ROOT / call['request_file'], ROOT / call['response_file']
        request = read(request_path)
        if request['dispatch_id'] is None:
            final_images = request['images']
            provenance[request_path.relative_to(ROOT).as_posix()] = sha(request_path)
            continue
        response = read(response_path)
        choice = json.loads(response['response_text'])['choices'][0]
        if choice['finish_reason'] != 'stop' or choice['message']['content'] != call['raw']:
            raise ValueError('源核验回答不一致或非正常结束')
        parsed = json.loads(call['raw'])
        if parsed != call['parsed']:
            raise ValueError('源回答解析不一致')
        if images is None:
            images = request['images']
        elif images != request['images']:
            raise ValueError('本诊断只接收同供图的完整核验来源')
        for index, review in enumerate(parsed['reviews']):
            records.append({'source_record_id': request['dispatch_id'],
                            'source_response_sha256': sha(response_path),
                            'source_answer_pointer': '/reviews/' + str(index),
                            'review': review})
        for path in (request_path, response_path):
            provenance[path.relative_to(ROOT).as_posix()] = sha(path)
    if len(records) != len(task_ids) or {r['review']['task_id'] for r in records} != set(task_ids):
        raise ValueError('核验目录不完整或重复，不能挑选记录')
    if final_images is None or {im['image_id']: im['sha256'] for im in final_images} != {im['image_id']: im['sha256'] for im in images}:
        raise ValueError('原最终交接供图缺失或与核验图池不同')
    images = final_images  # 保留原最终请求的图像顺序，不因去重而重新排序。
    ledger = summary['task_ledger']
    original_input = SOURCE / '仅原图与规则.json'
    context = {'case_id': summary['case_id'], 'contract_version': contract.VERSION,
               'instruction': contract.INSTRUCTION,
               'historical_rule': read(original_input)['rule_card'],
               'required_output_keys': sorted(contract.KEYS), 'character_limits': contract.LIMITS,
               'field_states': ledger['field_states'], 'task_ids': task_ids,
               'unresolved_task_ids': [gap['task_id'] for gap in ledger['unresolved_items']],
               'review_records': records,
               'source_policy': '完整真实核验各提供一次；它们是待独立评分的模型声明，不是人工真值。请据此交接，不重新进行现场取证或改判。'}
    for image in images:
        path = ROOT / image['path']
        if sha(path) != image['sha256']:
            raise ValueError('图像摘要变化')
        provenance[path.relative_to(ROOT).as_posix()] = sha(path)
    source_summary = SOURCE / '运行结果/H01_fixed/分支汇总.json'
    provenance[source_summary.relative_to(ROOT).as_posix()] = sha(source_summary)
    provenance[original_input.relative_to(ROOT).as_posix()] = sha(original_input)
    return {'context': context, 'images': images, 'source_sha256': provenance}


def code_hashes():
    paths = [Path(__file__), Path(contract.__file__), ROOT / '代码/巡检条款协作开发运行.py',
             ROOT / '代码/巡检条款协作控制.py', ROOT / '代码/巡检视觉自动取证.py']
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in paths}


def prepare():
    if OUT.exists():
        raise FileExistsError('已有本版设置，不覆盖')
    import 巡检条款协作开发运行 as runtime
    runtime.check()  # 只核对历史冻结来源与费率，不连接网络。
    packet = build_context()
    original = read(SOURCE / '开发设置.json')
    OUT.mkdir()
    save(OUT / '待运行输入.json', packet)
    save(OUT / '接口设置.json', {
        'version': VERSION, 'prepared_utc': datetime.now(timezone.utc).isoformat(),
        'scope': '仅最终交接接口诊断，复用唯一已完成四项核验的H01固定分支；不比较协作优劣',
        'selection': '按已发生的格式故障选择接口诊断，不按业务结论正确性选样本，不能用于效果估计',
        'max_new_calls': 1, 'automatic_retries': 0, 'output_token_limit': 1800,
        'temperature': 0, 'thinking': {'type': 'disabled'}, 'response_format': {'type': 'json_object'},
        'model_requested': original['model_requested'], 'expected_returned_model': original['expected_returned_model'],
        'changes': ['明确顶层字段及长度', '核验记录各完整提供一次，删除重复副本',
                    '终稿不再重复接收共同初稿，以完整已核验记录、原图和原R01规则为交接依据',
                    '不输入失败终稿或作者错误诊断'],
        'unchanged': ['R01业务输出和判据', '真实核验声明', '原图', '模型及1800输出token上限'],
        'source_sha256': packet['source_sha256'], 'input_sha256': sha(OUT / '待运行输入.json'),
        'code_sha256': code_hashes(), 'source_profile_sha256': sha(SOURCE / '开发设置.json'),
        'estimate_basis': '沿用上轮每次12000假定输入tokens、1800最大输出及历史截图；非实际账单或硬费用上限',
        'estimated_page_units': [0.02349, 0.04698], 'currency': '历史页面金额单位，币种待账单核实',
        'actual_charge': None, 'semantic_score': None, 'old_source_run_calls': 7,
        'human_reference_in_model_input': False, 'failed_final_in_model_input': False,
        'test_type': '开发接口诊断；不产生新的视觉观察或协作对照，不能回填v0.1成功'} )
    print(json.dumps({'prepared': True, 'new_API_calls': 0, 'max_future_calls': 1}, ensure_ascii=False))


def check():
    import 巡检条款协作开发运行 as runtime
    runtime.check()
    profile = read(OUT / '接口设置.json')
    if profile['code_sha256'] != code_hashes() or sha(OUT / '待运行输入.json') != profile['input_sha256']:
        raise ValueError('代码或输入变化，停止')
    if sha(SOURCE / '开发设置.json') != profile['source_profile_sha256']:
        raise ValueError('历史设置原件变化')
    for relative, checksum in profile['source_sha256'].items():
        if sha(ROOT / relative) != checksum:
            raise ValueError('源原件变化')
    if build_context() != read(OUT / '待运行输入.json'):
        raise ValueError('无法无损重建待运行输入')
    return profile


def run():
    profile = check()
    folder = OUT / '运行结果'
    if folder.exists():
        raise FileExistsError('已有本次诊断记录，不自动重试')
    # 网络能力只在显式run入口启用。
    import 巡检条款协作开发运行 as runtime
    packet = read(OUT / '待运行输入.json')
    key = runtime.base.get_key()
    folder.mkdir()
    for relative in profile['code_sha256']:
        (folder / Path(relative).name).write_bytes((ROOT / relative).read_bytes())
    result = runtime.invoke(folder, '单次交接诊断', packet['context'], packet['images'],
                            'handoff_summarizer', key, profile)
    validation = contract.validate(result.get('raw'), result.get('finish_reason'), packet['context'])
    if result.get('error'):
        validation['issues'].insert(0, result['error'])
        validation['accepted_as_structured_handoff'] = False
    save(folder / '接口验证.json', {'actual_calls': 1, 'result_file': '单次交接诊断_结果.json',
                                   'validation': validation, 'semantic_score': None,
                                   'note': '只是已见记录的最终交接接口诊断，不是新视觉取证或协作收益。'})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    for name in ('prepare', 'check', 'run'):
        mode.add_argument('--' + name, action='store_true')
    args = parser.parse_args()
    if args.prepare:
        prepare()
    elif args.check:
        check(); print('接口设置与来源一致；API调用0次')
    else:
        run()


if __name__ == '__main__':
    main()
