# -*- coding: utf-8 -*-
"""为阶段3冻结主样本（20例）抽取可见光与红外首帧，并生成甲乙独立参考空白包。只读视频，不调用 API。"""
import json, hashlib, io, os
from pathlib import Path
import cv2
import numpy as np

ROOT=Path(r'E:\Industrial O&M')
D=ROOT/'实验/Q1候选普查_20261202/主实验主样本_20261220'
frozen=json.loads((D/'主样本选点_20_冻结.json').read_text(encoding='utf-8'))
OUT=D/'独立参考准备_20261220'
IMG=OUT/'原图'
IMG.mkdir(parents=True, exist_ok=True)

def sha_bytes(b): return hashlib.sha256(b).hexdigest()
def sha_file(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def imwrite_u(path,img):
    ok,buf=cv2.imencode('.png',img)
    if not ok: raise IOError('encode failed '+str(path))
    buf.tofile(str(path))

records=[]
for c in frozen['chosen']:
    split,name=c['point_key'].split(':',1)
    d=ROOT/f'数据/InspecSafe-V1/data/{split}/DATA_PATH/{split}/Other_modalities/{name}'
    rec={'slot':c['slot'],'tail':c['tail'],'point_key':c['point_key'],'device_id':c['device_id'],'images':{}}
    for mode in ('visible','infrared'):
        vids=list(d.glob(f'*{mode}*.mp4'))+list(d.glob(f'*{mode.capitalize()}*.mp4'))
        vids=sorted(set(vids))
        if len(vids)!=1:
            raise RuntimeError(f'{c["tail"]} {mode} video count {len(vids)}')
        vp=vids[0]
        cap=cv2.VideoCapture(str(vp))
        if not cap.isOpened(): raise RuntimeError('open failed '+str(vp))
        ok,frame=cap.read(); fps=cap.get(cv2.CAP_PROP_FPS); n=int(cap.get(cv2.CAP_PROP_FRAME_COUNT)); cap.release()
        if not ok or frame is None: raise RuntimeError('read failed '+str(vp))
        outp=IMG/f'{c["slot"]}_{mode}.png'
        imwrite_u(outp,frame)
        rec['images'][mode]={'source_video':str(vp.relative_to(ROOT)).replace('\\','/'),
            'source_video_sha256':sha_file(vp),'frame_index':0,'image':f'原图/{c["slot"]}_{mode}.png',
            'image_sha256':sha_file(outp),'width':int(frame.shape[1]),'height':int(frame.shape[0])}
    records.append(rec)

(OUT/'首帧抽取登记.json').write_text(json.dumps({'created':'2026-12-20','version':'stage3-main-sample-frames-v1','frame_policy':'各录像首个解码帧，严格同步未验证','cases':records},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')

# 空白参考表
rows=[]
for c in frozen['chosen']:
    rows.append(f'| {c["slot"]} | {c["labels_guard"]} |  |  |  |  |  |')
table='\n'.join(rows)
ref=f'''# 阶段3 主样本独立参考表（空白） 评分者：____

填表日期：____　此前是否看过本样本任何模型输出或他人判断：____　是否放大查看：____

请只依据 `原图/` 的可见光与红外首帧填写，未知写“不确定”，不猜。本表保存并记录提交时间后不得修改。

| 编号 | 结构标签（仅用于分层，不预设答案） | 读数参考（首帧十字测点，如可读） | 目标对象（输送带或托辊）定位及位置 | 候选结构（栏杆或网罩）定位及位置 | 同区段关系（supported / uncertain）及依据 | 筛查状态（ready_for_clause_review / insufficient_evidence）及主要缺口 |
| --- | --- | --- | --- | --- | --- | --- |
{table}

填写口径：防护功能未证实本身不作为筛查门槛；只有目标对象、候选结构都能定位且同区段关系有图像依据时才填 ready_for_clause_review。两侧画面是否同一区段须用物理地标核对，同一来源编号不等于同覆盖或同步。
'''
first=f'''# 阶段3 主样本独立参考与盲评材料 先读说明

本目录用于阶段3完整协作主实验的独立参考建立，样本为2026-12-20冻结的20例（M01–M20）。

## 材料

- `原图/`：每例 `Mxx_visible.png` 与 `Mxx_infrared.png`，为各录像首个解码帧。
- `首帧抽取登记.json`：原视频路径、摘要、帧号与尺寸。
- `独立参考包_甲/`、`独立参考包_乙/`：各自一份空白《独立参考表》与登记表，另附图目录副本。

## 要求

1. 两名评分者各自独立完成，提交前不讨论、不查看对方结果。
2. 先于任何模型输出建立参考并冻结保存，不得根据模型输出回改。
3. 允许放大查看，但须登记。
4. 参考建立后按《判据与评分细则 v1.2》第6、7节用于后续盲评；未评项保持空白。
5. 冻结样本只用于本轮正式评价，不用于调试、预跑或提示词试改。
'''
for who in ('甲','乙'):
    pkg=OUT/f'独立参考包_{who}'
    (pkg/'图片').mkdir(parents=True,exist_ok=True)
    for f in IMG.glob('*.png'):
        (pkg/'图片'/f.name).write_bytes(f.read_bytes())
    (pkg/'独立参考表_空白.md').write_text(ref.replace('评分者：____',f'评分者：{who}'),encoding='utf-8')
    (pkg/'先读说明.md').write_text(first,encoding='utf-8')
    (pkg/'评分者登记.md').write_text(f'# 评分者登记（{who}）\n\n| 项 | 填写 |\n| --- | --- |\n| 身份或角色 |  |\n| 是否参与参考建立 |  |\n| 建立参考前是否看过本样本模型输出或作者诊断 |  |\n| 参考表提交时间 |  |\n',encoding='utf-8')
(OUT/'先读说明.md').write_text(first,encoding='utf-8')
print('frames',len(records),'out',OUT)