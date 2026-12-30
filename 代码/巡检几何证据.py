"""给定自动测点和已记录区域，计算像素包含关系；不判断物体或跨图对应。"""
from __future__ import annotations

import math

VERSION = "pixel-membership-v1.0"


def _finite(x):
    return type(x) in (int, float) and math.isfinite(x)


def region_in_original_ir(image, box, coordinate_system="image_pixels"):
    if not isinstance(box, list) or len(box) != 4 or not all(_finite(x) for x in box):
        return {"status": "invalid_region", "box_original_IR_pixels": None}
    w, h = image["size"]
    if coordinate_system == "normalized_0_to_1000_in_named_image":
        if not all(0 <= x <= 1000 for x in box):
            return {"status": "invalid_region", "box_original_IR_pixels": None}
        box = [box[0]*w/1000, box[1]*h/1000, box[2]*w/1000, box[3]*h/1000]
    elif coordinate_system != "image_pixels":
        return {"status": "unknown_coordinates", "box_original_IR_pixels": None}
    if not (0 <= box[0] < box[2] <= w and 0 <= box[1] < box[3] <= h):
        return {"status": "invalid_region", "box_original_IR_pixels": None}
    root = image.get("parent_image_id", image["image_id"])
    if root == "RGB":
        return {"status": "not_comparable", "box_original_IR_pixels": None,
                "reason": "RGB与IR没有已登记的标定变换，不能投影坐标"}
    if root != "IR":
        return {"status": "unknown_parent", "box_original_IR_pixels": None}
    if image["image_id"] != "IR":
        t = image.get("transform", {})
        crop = t.get("crop_box_in_parent_pixels");scale = t.get("scale_xy")
        if not (isinstance(crop, list) and len(crop) == 4 and all(_finite(x) for x in crop)
                and isinstance(scale, list) and len(scale) == 2 and all(_finite(x) and x > 0 for x in scale)):
            return {"status": "invalid_transform", "box_original_IR_pixels": None}
        box = [box[0]/scale[0]+crop[0], box[1]/scale[1]+crop[1],
               box[2]/scale[0]+crop[0], box[3]/scale[1]+crop[1]]
    return {"status": "mapped", "box_original_IR_pixels": box}


def membership(point, mapped):
    if mapped["status"] == "not_comparable": return "not_comparable"
    if mapped["status"] != "mapped" or not isinstance(point, list) or len(point) != 2 or not all(_finite(x) for x in point):
        return "unknown"
    left, top, right, bottom = mapped["box_original_IR_pixels"]
    return "inside" if left <= point[0] < right and top <= point[1] < bottom else "outside"


def evidence(point, claims, images, source_coordinate_system):
    catalogue = {im["image_id"]: im for im in images}
    rows = []
    for claim in claims:
        if claim["type"] != "observation": continue
        content = claim["content"]
        iid = content.get("image_id", content.get("image"))
        box = content.get("box_pixels") if source_coordinate_system == "image_pixels" else content.get("box")
        mapped = region_in_original_ir(catalogue[iid], box, source_coordinate_system) if iid in catalogue else {"status":"unknown_image","box_original_IR_pixels":None}
        rows.append({"claim_ref": claim["id"], "image_id": iid, "source_box": box,
                     "source_coordinate_system": source_coordinate_system, **mapped,
                     "point_relation": membership(point, mapped)})
    return {"version": VERSION, "point_ref": "automatic_IR_marker", "given_point_original_IR_pixels": point,
            "IR_image_sha256": catalogue["IR"]["sha256"], "regions": rows,
            "box_convention": "left/top included; right/bottom excluded",
            "scope": "以自动测点候选为前提的纯几何事实，不证明测点定位正确、物体类型或双图同实例关系"}


def check_assertions(assertions, facts):
    issues = []
    expected = {row["claim_ref"]: row["point_relation"] for row in facts["regions"]}
    if not isinstance(assertions, list):
        return ["缺少geometry_assertions"]
    observed = {}
    for item in assertions:
        if not isinstance(item, dict) or not isinstance(item.get("claim_ref"), str):
            issues.append("几何断言格式无效");continue
        key = item["claim_ref"]
        if key in observed:issues.append("几何断言重复: "+key)
        observed[key] = item.get("point_relation")
        if key not in expected:issues.append("几何断言引用不存在: "+key)
        elif observed[key] != expected[key]:issues.append(f"{key}: 模型断言{observed[key]}与程序计算{expected[key]}不一致")
    if set(observed) != set(expected):issues.append("未完整覆盖已有观察的几何关系")
    return issues
