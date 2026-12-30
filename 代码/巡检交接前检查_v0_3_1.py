"""交接前检查已接受状态；不读取图像、生成判断或修改模型原话。"""
from 巡检条款协作控制 import FIELDS, STATES, screening_from_reported_states

VERSION = 'pre-handoff-consistency-v0.3.1'


def require_ready_for_handoff(ledger):
    states = ledger.get('field_states')
    if not isinstance(states, dict) or set(states) != set(FIELDS):
        raise ValueError('交接前停止：核验字段不完整，不补造结论')
    if any(not isinstance(states[f], str) or states[f] not in STATES[f] for f in FIELDS):
        raise ValueError('交接前停止：任务未完成或状态无效，不发送汇总请求')
    expected = screening_from_reported_states(states)
    if expected is None or states['screening'] != expected:
        raise ValueError('交接前停止：筛查结论与已声明前提矛盾；保留原话，须另行明确核验，不自动改答案')
    return {'check_version': VERSION, 'input_states_consistent': True,
            'semantic_correctness': None, 'model_answer_generated': False}
