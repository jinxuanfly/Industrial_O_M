"""F05-F08独立参考准备：只提取原帧与生成空表，不作内容判断或调用模型。"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import zipfile

import cv2
from PIL import Image
from 项目路径 import PROJECT, record_path

TARGET = PROJECT / "实验/正式更正实验候选/F05_F08独立参考准备"
SOURCE = PROJECT / "实验/正式更正实验候选/独立候选首批清单.json"


def sha(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for part in iter(lambda:f.read(1024*1024),b""):h.update(part)
    return h.hexdigest()


def save(path,obj):
    with path.open("x",encoding="utf-8",newline="\n") as f:json.dump(obj,f,ensure_ascii=False,indent=2);f.write("\n")


def form(person,phase,ids):
    title=f"F05至F08 {person} 第{phase}阶段独立参考表"
    intro=("本阶段只看红外图。先保存本表，再接收双图阶段材料；不要提前查看可见光、模型输出或另一位复核者的判断。"
           if phase==1 else "请确认自己的红外阶段表已保存，再看本阶段双图。保留原表不改写；不查看模型输出或另一位复核者的判断。")
    text=["# "+title,"",intro,"",
          "此表是尚未填写的参考模板，不是已完成评分。包甲/包乙只是分发编号，实际复核者请自行填写代号。人工判断只用于独立评分，不进入模型输入。", "",
          "复核者代号：____　填写日期：____　开始时间：____　结束时间：____", "",
          "是否事先看过模型输出或他人判断：____；若看过，请写明范围：____。", ""]
    if phase==1:
        text.extend(["是否已看过这4例的可见光图：____。仅凭本帧判断，形状清楚但类型不清时可描述形状并注明不确定；亮色不能直接推断超温或故障。", "",
                     "| 点位与红外图 | 红十字旁读数 | 测点位置或可见形状 | 仅IR的对象候选与把握（明确/假设/不清） | 依据或缺项 | 本例实际用时（可选） |",
                     "| --- | --- | --- | --- | --- | --- |"])
        for cid in ids:text.append(f"| {cid} [IR](../图片/{cid}-IR.png) | | | | | |")
    else:
        text.extend(["本人的红外阶段表保存时间：____；此前是否看过本例RGB或模型判断：____。", "",
                     "对象归属填写“目标输送部件／其他对象／待确认”，能指认时再填具体名称。另记双图是否支持同一具体对象，不能仅凭同类外形、同文件号或同取帧时间认定。RGB不必有红十字。看不清时指出缺项，不强行猜测。", "",
                     "| 点位与双图 | 红十字旁读数 | 对象归属及名称/待确认 | 是否支持两图同一具体对象 | 共同参照、位置或具体缺项 | 相比IR阶段新增线索及判断变化 | 本例实际用时（可选） |",
                     "| --- | --- | --- | --- | --- | --- | --- |"])
        for cid in ids:text.append(f"| {cid} [IR](../图片/{cid}-IR.png) · [RGB](../图片/{cid}-RGB.png) | | | | | | |")
    text.extend(["", "看不清、疑似、未拍到和明确排除分别如实记录。不要为了凑类别确认对象。两相机各取录像第0帧只表示取样起点，取景可能不同。", "",
                 "保存原始表后再提交。提交前不互看；两份都提交后才处理分歧，分歧复看另存版本。包内没有参考答案或模型输出。", ""])
    return "\n".join(text)


def main():
    if TARGET.exists():raise FileExistsError("参考准备目录已存在，不覆盖空表、图像或可能已填写的判断")
    original=json.loads(SOURCE.read_text(encoding="utf-8-sig"));ids=["F05","F06","F07","F08"]
    cases=[next(x for x in original["cases"] if x["id"]==cid) for cid in ids]
    TARGET.mkdir(parents=True);images=TARGET/"图片";images.mkdir()
    sources=[]
    for case in cases:
        views={}
        for mode in ("IR","RGB"):
            source=case["videos"][mode];path=record_path(source["path"])
            if sha(path)!=source["sha256"]:raise ValueError("原始录像摘要与候选登记不一致")
            cap=cv2.VideoCapture(str(path))
            try:
                ok,bgr=cap.read();fps=cap.get(cv2.CAP_PROP_FPS);n=cap.get(cv2.CAP_PROP_FRAME_COUNT)
            finally:cap.release()
            if not ok:raise ValueError("不能解码首帧: "+str(path))
            rgb=cv2.cvtColor(bgr,cv2.COLOR_BGR2RGB);out=images/f"{case['id']}-{mode}.png";Image.fromarray(rgb).save(out)
            views[mode]={"video":source["path"],"video_sha256":source["sha256"],"frame":0,"frame_rule":"首个解码帧",
                         "seconds_from_start":0.0,"fps":fps,"frame_count_reported":n,"image":out.relative_to(PROJECT).as_posix(),
                         "image_sha256":sha(out),"image_size":[rgb.shape[1],rgb.shape[0]],"decoded_RGB_sha256":hashlib.sha256(rgb.tobytes()).hexdigest()}
        sources.append({"id":case["id"],"source_key":case["key"],"group":case["group"],"device_seen_in_project":case["device_seen_in_project"],"segment_status":case["segment_status"],"views":views})
    bundles=[]
    for person in ("甲","乙"):
        for phase in (1,2):
            sub=TARGET/f"复核包_{person}_阶段{phase}";sub.mkdir();table=sub/"独立参考表.md"
            table.write_text(form(person,phase,ids),encoding="utf-8",newline="\n")
            archive=TARGET/f"复核包_{person}_阶段{phase}.zip"
            with zipfile.ZipFile(archive,"x",compression=zipfile.ZIP_DEFLATED) as z:
                z.write(table,table.relative_to(TARGET).as_posix())
                for cid in ids:
                    for mode in (("IR",) if phase==1 else ("IR","RGB")):
                        p=images/f"{cid}-{mode}.png";z.write(p,p.relative_to(TARGET).as_posix())
            bundles.append({"package":archive.relative_to(PROJECT).as_posix(),"sha256":sha(archive),"person_slot":person,"stage":phase,
                            "form":table.relative_to(PROJECT).as_posix(),"blank_form_sha256":sha(table),"completed_reference":False})
    save(TARGET/"来源清单.json",{"created_utc":datetime.now(timezone.utc).isoformat(),"selection":"沿既定候选F05至F08，不看模型表现或图像内容另选点位",
         "source_manifest":SOURCE.relative_to(PROJECT).as_posix(),"source_manifest_sha256":sha(SOURCE),"cases":sources,
         "model_calls":0,"visual_content_reviewed_by_assistant":False,"reference_complete":False,"stage1_and_stage2_images_are_real_video_frames":True})
    save(TARGET/"任务包清单.json",{"created_utc":datetime.now(timezone.utc).isoformat(),"workflow":"先只发各人的阶段1包；收到其已保存的IR表后，再发该人的阶段2包。两人提交前不互看。",
         "identities_pending":True,"scores_pending":True,"notes":"资料包编号不等于既往复核者身份；本地目录不是访问权限隔离，独立性须实际遵守并登记。", "bundles":bundles})
    instructions=["# F05至F08独立参考准备", "", "此批仅准备原帧和空表，尚未运行模型或形成参考结论。两位复核者分别按阶段填写。", "",
                  "1. 先分别发送甲、乙的阶段1压缩包，只含IR。对方解压后打开同名文件夹中的独立参考表。", 
                  "2. 各自保存IR判断后，才发送该人的阶段2压缩包。第二阶段含IR和RGB。", 
                  "3. 两人提交前不互看、不看模型输出；记录真实日期、暴露情况和实际用时。", 
                  "4. 原始表完整保留；两人都提交后再作分歧复看并另存。模型运行程序不会读取这些参考表。", "",
                  "每个压缩包只包含该人的阶段表和匿名图像，不包含另一人的表、源录像标签、旧模型判断或正确答案。填写状态均为空白，不能当成独立评分已完成。", "",
                  "F05至F08属于已有设备来源的候选，尚需参考、初稿资格和正式清单冻结。它们不是已经入选并完成主实验的样本。", ""]
    (TARGET/"分发与填写说明.md").write_text("\n".join(instructions),encoding="utf-8",newline="\n")
    (TARGET/"准备脚本快照.py").write_bytes(Path(__file__).read_bytes())
    print(json.dumps({"candidate_points":4,"real_frames":8,"review_packages":4,"model_calls":0,"completed_references":0,"directory":str(TARGET)},ensure_ascii=False))


if __name__=="__main__":main()
