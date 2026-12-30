"""只读回溯审计；不会调用模型或修改原件。软件故障夹具不保存为研究结果。"""
import ast
from contextlib import redirect_stdout
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / '论文/实验回溯审计_20261126_核查记录.json'


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    if OUT.exists():
        raise FileExistsError('本次审计已保存，不覆盖')
    import 巡检正式配对结果核查 as formal
    import 巡检条款协作开发运行 as runtime
    import 巡检条款协作离线验收 as controller_tests
    import 巡检条款交接契约离线验收_v0_2 as contract_tests
    source = runtime.STAGE.parent
    old_h = source / '配对试行_v0.1'
    diag = source / '交接接口修复_v0.2'
    scopes = [formal.experiment.STAGE / '运行结果',
              ROOT / '实验/正式更正实验候选/主实验登记_v0.1/共同记录准备_v0.1/运行结果',
              old_h, runtime.STAGE / '运行结果', diag / '运行结果']
    protected = {p for folder in scopes for p in folder.rglob('*') if p.is_file()}
    code = [p for p in (ROOT / '代码').glob('*.py') if p.resolve() != Path(__file__).resolve()]
    archive = ROOT / '归档/旧实验'
    protected.update(code)
    protected.update(archive / name for name in ['巡检更新开销回放.py','巡检共享证据回放.py','巡检交接纠错回放.py'])
    baseline = {p.relative_to(ROOT).as_posix(): sha(p) for p in sorted(protected)}
    syntax_errors, archive_path_references = [], []
    for path in code:
        # 解析时不执行源码，也不输出字符串常量，防止暴露旧配置中的密钥。
        try:
            tree = ast.parse(path.read_text(encoding='utf-8-sig'))
        except (SyntaxError, UnicodeError) as exc:
            syntax_errors.append({'file':path.name,'exception':type(exc).__name__})
            continue
        for node in ast.walk(tree):
            if isinstance(node,ast.Constant) and isinstance(node.value,str):
                if any(s in node.value for s in ['归档/旧实验','归档\\旧实验','巡检更新开销结果.json','巡检共享证据结果.json','巡检交接纠错结果.json']):
                    archive_path_references.append({'file':path.name,'line':node.lineno})
    def deny(*args, **kwargs):
        raise RuntimeError('本审计禁止API调用和读取密钥')
    captured = {}
    with patch.object(runtime.base,'api_request',side_effect=deny), patch.object(runtime.base,'get_key',side_effect=deny):
        def capture(path, obj, **kwargs): captured['formal'] = obj
        with patch.object(formal.base,'save',side_effect=capture), redirect_stdout(io.StringIO()):
            formal.main()
        suite = unittest.TestSuite([
            unittest.defaultTestLoader.loadTestsFromTestCase(controller_tests.ControllerChecks),
            unittest.defaultTestLoader.loadTestsFromTestCase(contract_tests.ContractTests)])
        tests = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
        # 仅内存中的接口协议故障，不含业务观察，不写入任何实验目录。
        profile = runtime.base.read(runtime.LOCK)
        malformed = {'transport_ok':True,'seconds':0.0,'response_text':json.dumps({
            'model':profile['expected_returned_model'],'choices':[{}]})}
        with patch.object(runtime.base,'api_request',return_value=malformed), patch.object(runtime.base,'save',return_value=None):
            fault = runtime.invoke(Path('SOFTWARE_CONTRACT_ONLY'),'no_real_call',
                                   {'case_id':'SOFTWARE_CONTRACT_ONLY'},[],'software_test',None,profile)
    records = []
    def check_record(answer_path, transport, raw, usage, model, parsed=None):
        response = json.loads(transport['response_text'])
        exact = (transport['transport_ok'] and response['choices'][0]['message']['content'] == raw
                 and response.get('usage') == usage and response.get('model') == model)
        if parsed is not None:
            exact = exact and json.loads(raw) == parsed
        records.append({'path':answer_path.relative_to(ROOT).as_posix(), 'sha256':sha(answer_path),
                        'transport_raw_usage_model_match':bool(exact)})
        if not exact:
            raise AssertionError('保存记录不一致:'+str(answer_path))
    shared_folder = scopes[1]
    for path in shared_folder.rglob('*_回答.json'):
        data = read(path)
        check_record(path,data['transport'],data['raw'],data['usage'],data['returned_model'],data.get('parsed'))
    for folder in (formal.experiment.STAGE / '运行结果').iterdir():
        if folder.is_dir():
            for path in folder.glob('*/*_回答.json'):
                data = read(path)
                check_record(path,data['transport'],data['raw'],data['usage'],data['returned_model'],data.get('parsed'))
    for path in old_h.glob('*.result.json'):
        data = read(path)
        transport = read(path.with_name(path.name.replace('.result.json','.response.json')))
        check_record(path,transport,data['answer'],data['usage'],data['model'])
    for folder in (runtime.STAGE / '运行结果',diag / '运行结果'):
        for path in folder.rglob('*_结果.json'):
            data = read(path)
            check_record(path,read(ROOT/data['response_file']),data['raw'],data['usage'],data['returned_model'],data.get('parsed'))
    formal_report = captured['formal']
    result = {
        'created_utc':datetime.now(timezone.utc).isoformat(),
        'scope': '全根目录Python语法与静态路径扫描；深查关键历史回放及近期32条调用日志，非全部历史脚本逐行正确性证明',
        'source_scripts_scanned_excluding_this_audit':len(code), 'syntax_errors':syntax_errors,
        'direct_stopped_archive_path_references':archive_path_references,
        'deep_checked_saved_model_call_records':len(records), 'records':records,
        'formal_F07_F08_recomputed':{'calls':formal_report['actual_API_calls'],
            'checks':len(formal_report['checks']), 'all_passed':formal_report['all_integrity_checks_passed'],
            'model_query_batches':[r['model_query_batches'] for r in formal_report['results']],
            'semantic_scoring_completed':formal_report['independent_semantic_scoring_done']},
        'software_contract_tests':{'run':tests.testsRun,'passed':tests.wasSuccessful(),
            'failures':len(tests.failures),'errors':len(tests.errors),
            'fixture_scope':'仅内存软件控制夹具，不是研究样本、模型回答或评分'},
        'reproduced_fault':{'type':'仅内存软件接口异常夹具，无业务数据或实际API',
            'error':fault.get('error'), 'fatal_flag':fault['fatal'],
            'registered_policy_requires_stop_entire_run':True,
            'defect_reproduced':fault.get('error') is not None and fault['fatal'] is False},
        'new_API_calls':0, 'new_research_model_answers':0,
        'raw_sources_and_frozen_code_modified':False,
        'source_files_checked_before_after':len(baseline), 'source_sha256':baseline,
        'provider_bills_or_server_signatures_independently_verified':False,
        'audit_script_sha256':sha(Path(__file__)), 'semantic_scores':None}
    if baseline != {p.relative_to(ROOT).as_posix():sha(p) for p in sorted(protected)}:
        raise AssertionError('审计期间源文件变化，停止')
    with OUT.open('x',encoding='utf-8') as handle:
        json.dump(result,handle,ensure_ascii=False,indent=2); handle.write('\n')
    print(json.dumps({k:result[k] for k in ['source_scripts_scanned_excluding_this_audit','syntax_errors',
        'direct_stopped_archive_path_references','deep_checked_saved_model_call_records',
        'formal_F07_F08_recomputed','software_contract_tests','reproduced_fault',
        'new_API_calls','source_files_checked_before_after']},ensure_ascii=False))


if __name__ == '__main__':
    main()
