"""鉴权GET恢复后的单次H01配对；复用已冻结传输，不重试失败轮。"""
import json
from datetime import datetime, timezone
from pathlib import Path

import 巡检修正版配对运行_v0_3 as runner
import 巡检网络恢复配对_v0_3 as previous

RECOVERY = runner.STAGE.parent / '修正版组织流程_v0.3_网络恢复02'


def main():
    original = runner.STAGE
    runner.check()
    if RECOVERY.exists():
        raise FileExistsError('恢复02已有记录，不覆盖、不重复调用')
    diagnostic_path = original / '网络诊断_20261126_02.json'
    diagnostic = runner.base.read(diagnostic_path)
    auth_rows = [r for r in diagnostic['rows'] if r['probe'] in ('python_get_auth', 'curl_get_auth_stdin_config')]
    if len(auth_rows) != 2 or not all(r.get('http_status') == 200 and r.get('requested_model_listed') is True for r in auth_rows):
        raise ValueError('只读连接/鉴权未恢复，不发送生成请求')
    earlier = [original, original.parent / '修正版组织流程_v0.3_网络恢复01']
    prior_summaries = [runner.base.read(p/'运行结果/运行汇总.json') for p in earlier]
    prior_attempts = sum(len(s['calls']) for s in prior_summaries)
    if prior_attempts != 2 or any(any(c.get('raw') is not None for c in s['calls']) for s in prior_summaries):
        raise ValueError('前序状态变化，不能沿用本恢复依据')
    if prior_attempts + 12 > 24:
        raise ValueError('超过原24次尝试预算，不运行')
    RECOVERY.mkdir()
    (RECOVERY/'传输原件').mkdir()
    (RECOVERY/'输入登记.json').write_bytes((original/'输入登记.json').read_bytes())
    profile = runner.base.read(original/'事前设置.json')
    profile.update(created_utc=datetime.now(timezone.utc).isoformat(),
                   order=[['H01', 'fixed'], ['H01', 'roles']], max_total_new_calls=12,
                   scope='已见H01资料的单次连接恢复开发配对；不覆盖前两次失败，不计正式效果实验',
                   historical_cost_estimate=[0.28188, 0.56376],
                   network_recovery={
                       'reason': '只读GET模型列表在Python及curl鉴权200，原请求模型列出；连接外部状态已变化',
                       'diagnostic_file': runner.base.rel(diagnostic_path),
                       'diagnostic_sha256': runner.base.sha(diagnostic_path),
                       'earlier_attempts': prior_attempts, 'earlier_model_responses': 0,
                       'original_attempt_budget': 24, 'max_cumulative_attempts_this_stage': prior_attempts+12,
                       'automatic_retries': 0, 'same_model_images_prompts': True,
                       'driver_sha256': runner.base.sha(Path(__file__)),
                       'transport_driver_sha256': runner.base.sha(Path(previous.__file__))})
    runner.save(RECOVERY/'事前设置.json', profile)
    runner.save(RECOVERY/'网络恢复登记.json', profile['network_recovery'])
    previous.RECOVERY = RECOVERY
    runner.STAGE = RECOVERY
    runner.base.api_request = previous.curl_transport
    runner.run()


if __name__ == '__main__':
    main()
