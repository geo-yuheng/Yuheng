from typing import Dict, List, Optional, Tuple
from xml.etree.ElementTree import Element

from ..basic.model import BaseOsmModel
from ..component.type_constraint import Bounds, Member
from ..component.type_element import Node, Relation, Way

_METADATA_FIELDS = (
    "action",
    "timestamp",
    "uid",
    "user",
    "version",
    "changeset",
)
_INT_FIELDS = ("uid", "version", "changeset")

_ACTION_KEEP_EXISTING = "keep_existing"
_ACTION_TAKE_INCOMING = "take_incoming"
_ACTION_MERGE = "merge"


def _has_value(value: Optional[str]) -> bool:
    return value is not None and value != ""


def _has_numeric_value(value: Optional[str]) -> bool:
    return value is not None and value.strip() != ""


def _parse_optional_int(value: Optional[str]) -> Optional[int]:
    return int(value) if _has_numeric_value(value) else None


def _parse_visible(value: Optional[str]) -> Optional[bool]:
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized in ("false", "0"):
        return False
    if normalized in ("true", "1"):
        return True
    return None


def _prepare_incoming_attrib(
    element: Element,
) -> Tuple[Dict[str, str], Optional[bool]]:
    """Copy XML attrib safely, strip empty numeric fields, and parse visible."""
    # 拷贝 attrib，避免 Node.__init__ 在缺少 lat/lon 时原地修改 XML element。
    attrib: Dict[str, str] = dict(element.attrib)
    for field in _INT_FIELDS:
        if field in attrib and not _has_numeric_value(attrib[field]):
            attrib.pop(field)
    incoming_visible = _parse_visible(attrib.get("visible"))
    # BaseOsmModel.__init__ 用 bool(attrib.get("visible", "True")) 会把 "false" 错判为 True，
    # 因此先剔除原始字符串，构造对象后再按显式布尔结果赋值。
    attrib.pop("visible", None)
    return attrib, incoming_visible


def _is_deleted_or_hidden(
    action: Optional[str], visible: Optional[bool]
) -> bool:
    return action == "delete" or visible is False


def _has_local_edits(model: BaseOsmModel) -> bool:
    """Safely detect user edits without raising on coordless Node."""
    if model.has_tag_diff():
        return True
    if isinstance(model, Node):
        has_lat = hasattr(model, "lat")
        has_lon = hasattr(model, "lon")
        has_lat_backup = hasattr(model, "_Node__lat_backup")
        has_lon_backup = hasattr(model, "_Node__lon_backup")
        if has_lat != has_lat_backup or has_lon != has_lon_backup:
            return True
        if has_lat and has_lon:
            lat_backup = getattr(model, "_Node__lat_backup")
            lon_backup = getattr(model, "_Node__lon_backup")
            return model.lat != lat_backup or model.lon != lon_backup
        return False
    if isinstance(model, Way):
        nds_backup = getattr(model, "_Way__nds_backup", model.nds)
        return model.nds != nds_backup
    if isinstance(model, Relation):
        members_backup = getattr(
            model, "_Relation__members_backup", model.members
        )
        if model.members != members_backup:
            return True
        return any(member.has_diff() for member in model.members)
    return False


def _extract_model_attrib(model: BaseOsmModel) -> Dict[str, str]:
    attrib: Dict[str, str] = {"id": str(model.id)}
    for field in _METADATA_FIELDS:
        value = getattr(model, field, None)
        if value is not None:
            attrib[field] = str(value)
    return attrib


def _extract_node_attrib(node: Node) -> Dict[str, str]:
    attrib = _extract_model_attrib(node)
    lat = getattr(node, "lat", None)
    lon = getattr(node, "lon", None)
    if lat is not None:
        attrib["lat"] = str(lat)
    if lon is not None:
        attrib["lon"] = str(lon)
    return attrib


def _build_node(
    attrib: Dict[str, str],
    tag_dict: Dict[str, str],
    visible: Optional[bool],
) -> Node:
    node = Node(dict(attrib), tag_dict)
    if visible is False:
        node.visible = False
    return node


def _build_way(
    attrib: Dict[str, str],
    tag_dict: Dict[str, str],
    nd_list: List[int],
    visible: Optional[bool],
) -> Way:
    way = Way(dict(attrib), tag_dict, nd_list)
    if visible is False:
        way.visible = False
    return way


def _build_relation(
    attrib: Dict[str, str],
    tag_dict: Dict[str, str],
    member_list: List[Member],
    visible: Optional[bool],
) -> Relation:
    relation = Relation(dict(attrib), tag_dict, member_list)
    if visible is False:
        relation.visible = False
    return relation


def _decide_merge_strategy(
    existing_version: Optional[int],
    incoming_version: Optional[int],
    existing_deleted_or_hidden: bool,
    incoming_deleted_or_hidden: bool,
) -> Tuple[str, bool]:
    """Return (strategy, incoming_is_primary)."""
    # 双方均有明确数字 version 且不等时，严格以高版本为唯一权威快照，绝不从低版本回填任何字段。
    if existing_version is not None and incoming_version is not None:
        if incoming_version > existing_version:
            return _ACTION_TAKE_INCOMING, True
        if existing_version > incoming_version:
            return _ACTION_KEEP_EXISTING, False

    # 仅一方有明确 version：
    # - 双方均正常时互补合并（有版本一方为主）；
    # - 任一方为删除/不可见时严格以有版本记录为主，既不给删除记录回填旧数据，也不让无版本删除污染有版本正常记录。
    if existing_version is not None and incoming_version is None:
        if existing_deleted_or_hidden or incoming_deleted_or_hidden:
            return _ACTION_KEEP_EXISTING, False
        return _ACTION_MERGE, False

    if existing_version is None and incoming_version is not None:
        if existing_deleted_or_hidden or incoming_deleted_or_hidden:
            return _ACTION_TAKE_INCOMING, True
        return _ACTION_MERGE, True

    # 同版本（相等或均无 version）：
    # - 一方删除/不可见、另一方正常时，保留删除/不可见状态且绝不回填旧数据；
    # - 其余情况执行互补合并。
    if existing_deleted_or_hidden and not incoming_deleted_or_hidden:
        return _ACTION_KEEP_EXISTING, False
    if incoming_deleted_or_hidden and not existing_deleted_or_hidden:
        return _ACTION_TAKE_INCOMING, True
    return _ACTION_MERGE, False


def _merge_complementary_data(
    existing: BaseOsmModel,
    existing_attrib: Dict[str, str],
    incoming_attrib: Dict[str, str],
    incoming_tags: Dict[str, str],
    incoming_visible: Optional[bool],
    incoming_is_primary: bool,
    is_node: bool = False,
) -> Tuple[Dict[str, str], Dict[str, str], Optional[bool]]:
    """Complementary merge for same-version or partially-versioned duplicates."""
    if incoming_is_primary:
        primary_attrib = dict(incoming_attrib)
        secondary_attrib = existing_attrib
        primary_tags = dict(incoming_tags)
        secondary_tags = existing.tags
    else:
        primary_attrib = dict(existing_attrib)
        secondary_attrib = incoming_attrib
        primary_tags = dict(existing.tags)
        secondary_tags = incoming_tags

    primary_attrib["id"] = str(existing.id)
    fields_to_merge = (
        _METADATA_FIELDS + ("lat", "lon") if is_node else _METADATA_FIELDS
    )
    for field in fields_to_merge:
        if not _has_value(primary_attrib.get(field)) and _has_value(
            secondary_attrib.get(field)
        ):
            primary_attrib[field] = secondary_attrib[field]

    # 若双方均处于删除/不可见态，合并后保留 delete 语义与 visible=False。
    if (
        primary_attrib.get("action") != "delete"
        and secondary_attrib.get("action") == "delete"
    ):
        primary_attrib["action"] = "delete"

    merged_tags = dict(primary_tags)
    for key, value in secondary_tags.items():
        if key not in merged_tags or (merged_tags[key] == "" and value != ""):
            merged_tags[key] = value

    merged_visible: Optional[bool] = (
        False
        if (existing.visible is False or incoming_visible is False)
        else True
    )
    return primary_attrib, merged_tags, merged_visible


def _merge_into_edited_existing(
    existing: BaseOsmModel,
    incoming_attrib: Dict[str, str],
    incoming_tags: Dict[str, str],
    incoming_visible: Optional[bool],
    nd_list: Optional[List[int]] = None,
    member_list: Optional[List[Member]] = None,
) -> None:
    """Backfill missing complementary data in-place without resetting user diff baselines."""
    for field in _METADATA_FIELDS:
        current_val = getattr(existing, field, None)
        raw_val = incoming_attrib.get(field)
        if field in _INT_FIELDS:
            if current_val is None and _has_numeric_value(raw_val):
                setattr(existing, field, int(raw_val))
        elif not _has_value(current_val) and _has_value(raw_val):
            setattr(existing, field, raw_val)

    tags_backup = getattr(existing, "_BaseOsmModel__tags_backup", None)
    for key, value in incoming_tags.items():
        if key not in existing.tags:
            if tags_backup is None or key not in tags_backup:
                existing.tags[key] = value
                if tags_backup is not None:
                    tags_backup[key] = value
        elif (
            existing.tags[key] == ""
            and value != ""
            and (
                tags_backup is None
                or (key in tags_backup and tags_backup[key] == "")
            )
        ):
            existing.tags[key] = value
            if tags_backup is not None:
                tags_backup[key] = value

    if isinstance(existing, Node):
        if not (hasattr(existing, "lat") and hasattr(existing, "lon")):
            if _has_value(incoming_attrib.get("lat")) and _has_value(
                incoming_attrib.get("lon")
            ):
                lat_val = float(incoming_attrib["lat"])
                lon_val = float(incoming_attrib["lon"])
                existing.lat = lat_val
                existing.lon = lon_val
                setattr(existing, "_Node__lat_backup", lat_val)
                setattr(existing, "_Node__lon_backup", lon_val)
    elif isinstance(existing, Way) and nd_list:
        nds_backup = getattr(existing, "_Way__nds_backup", None)
        if not existing.nds and not nds_backup:
            existing.nds = list(nd_list)
            if nds_backup is not None:
                setattr(existing, "_Way__nds_backup", list(nd_list))
    elif isinstance(existing, Relation) and member_list:
        members_backup = getattr(existing, "_Relation__members_backup", None)
        if not existing.members and not members_backup:
            cloned = _clone_members(member_list)
            existing.members = cloned.copy()
            if members_backup is not None:
                setattr(existing, "_Relation__members_backup", cloned.copy())

    if incoming_visible is False:
        existing.visible = False


def _clone_members(member_list: List[Member]) -> List[Member]:
    return [
        Member(element_type=m.type, role=m.role, ref=m.ref)
        for m in member_list
    ]


def parse(element: Element):
    # judge whether is N/W/R then invoke function.
    pass


def pre_parse_classify(node_dict, way_dict, relation_dict, bounds_list, root):
    for element in root:
        if element.tag == "node":
            parse_node(node_dict, element)
        elif element.tag == "way":
            parse_way(way_dict, element)
        elif element.tag == "relation":
            parse_relation(relation_dict, element)
        elif element.tag == "bounds":
            bounds_list.append(Bounds(element.attrib))
        else:
            # raise TypeError('Unexpected element tag type: ' + element.tag)
            pass


def parse_node(node_dict, element: Element):
    attrib, incoming_visible = _prepare_incoming_attrib(element)
    tag_dict: Dict[str, str] = {}
    for sub_element in element:
        tag_dict[sub_element.attrib["k"]] = sub_element.attrib["v"]
    element_id = int(attrib["id"])
    existing = node_dict.get(element_id)
    if existing is None:
        node_dict[element_id] = _build_node(attrib, tag_dict, incoming_visible)
        return

    strategy, incoming_is_primary = _decide_merge_strategy(
        existing_version=existing.version,
        incoming_version=_parse_optional_int(attrib.get("version")),
        existing_deleted_or_hidden=_is_deleted_or_hidden(
            existing.action, existing.visible
        ),
        incoming_deleted_or_hidden=_is_deleted_or_hidden(
            attrib.get("action"), incoming_visible
        ),
    )

    if _has_local_edits(existing):
        if strategy == _ACTION_MERGE:
            _merge_into_edited_existing(
                existing=existing,
                incoming_attrib=attrib,
                incoming_tags=tag_dict,
                incoming_visible=incoming_visible,
            )
        return

    if strategy == _ACTION_KEEP_EXISTING:
        return
    if strategy == _ACTION_TAKE_INCOMING:
        node_dict[element_id] = _build_node(attrib, tag_dict, incoming_visible)
        return

    merged_attrib, merged_tags, merged_visible = _merge_complementary_data(
        existing=existing,
        existing_attrib=_extract_node_attrib(existing),
        incoming_attrib=attrib,
        incoming_tags=tag_dict,
        incoming_visible=incoming_visible,
        incoming_is_primary=incoming_is_primary,
        is_node=True,
    )
    node_dict[element_id] = _build_node(
        merged_attrib, merged_tags, merged_visible
    )


def parse_way(way_dict, element: Element):
    attrib, incoming_visible = _prepare_incoming_attrib(element)
    tag_dict: Dict[str, str] = {}
    nd_list: List[int] = []

    for sub_element in element:
        if sub_element.tag == "nd":
            nd_list.append(int(sub_element.attrib["ref"]))
        elif sub_element.tag == "tag":
            tag_dict[sub_element.attrib["k"]] = sub_element.attrib["v"]
        else:
            raise TypeError(
                f"Unexpected element tag type: {sub_element.tag} in Way"
            )
    element_id = int(attrib["id"])
    existing = way_dict.get(element_id)
    if existing is None:
        way_dict[element_id] = _build_way(
            attrib, tag_dict, nd_list, incoming_visible
        )
        return

    strategy, incoming_is_primary = _decide_merge_strategy(
        existing_version=existing.version,
        incoming_version=_parse_optional_int(attrib.get("version")),
        existing_deleted_or_hidden=_is_deleted_or_hidden(
            existing.action, existing.visible
        ),
        incoming_deleted_or_hidden=_is_deleted_or_hidden(
            attrib.get("action"), incoming_visible
        ),
    )

    if _has_local_edits(existing):
        if strategy == _ACTION_MERGE:
            _merge_into_edited_existing(
                existing=existing,
                incoming_attrib=attrib,
                incoming_tags=tag_dict,
                incoming_visible=incoming_visible,
                nd_list=nd_list,
            )
        return

    if strategy == _ACTION_KEEP_EXISTING:
        return
    if strategy == _ACTION_TAKE_INCOMING:
        way_dict[element_id] = _build_way(
            attrib, tag_dict, nd_list, incoming_visible
        )
        return

    merged_attrib, merged_tags, merged_visible = _merge_complementary_data(
        existing=existing,
        existing_attrib=_extract_model_attrib(existing),
        incoming_attrib=attrib,
        incoming_tags=tag_dict,
        incoming_visible=incoming_visible,
        incoming_is_primary=incoming_is_primary,
    )
    primary_nds = nd_list if incoming_is_primary else existing.nds
    secondary_nds = existing.nds if incoming_is_primary else nd_list
    merged_nds = list(primary_nds) if primary_nds else list(secondary_nds)
    way_dict[element_id] = _build_way(
        merged_attrib, merged_tags, merged_nds, merged_visible
    )


def parse_relation(relation_dict, element: Element):
    attrib, incoming_visible = _prepare_incoming_attrib(element)
    tag_dict: Dict[str, str] = {}
    member_list: List[Member] = []

    for sub_element in element:
        if sub_element.tag == "member":
            member_list.append(
                Member(
                    element_type=sub_element.attrib["type"],
                    role=sub_element.attrib["role"],
                    ref=int(sub_element.attrib["ref"]),
                )
            )
        elif sub_element.tag == "tag":
            tag_dict[sub_element.attrib["k"]] = sub_element.attrib["v"]
        else:
            raise TypeError(
                f"Unexpected element tag type: {sub_element.tag} in Relation"
            )
    element_id = int(attrib["id"])
    existing = relation_dict.get(element_id)
    if existing is None:
        relation_dict[element_id] = _build_relation(
            attrib, tag_dict, member_list, incoming_visible
        )
        return

    strategy, incoming_is_primary = _decide_merge_strategy(
        existing_version=existing.version,
        incoming_version=_parse_optional_int(attrib.get("version")),
        existing_deleted_or_hidden=_is_deleted_or_hidden(
            existing.action, existing.visible
        ),
        incoming_deleted_or_hidden=_is_deleted_or_hidden(
            attrib.get("action"), incoming_visible
        ),
    )

    if _has_local_edits(existing):
        if strategy == _ACTION_MERGE:
            _merge_into_edited_existing(
                existing=existing,
                incoming_attrib=attrib,
                incoming_tags=tag_dict,
                incoming_visible=incoming_visible,
                member_list=member_list,
            )
        return

    if strategy == _ACTION_KEEP_EXISTING:
        return
    if strategy == _ACTION_TAKE_INCOMING:
        relation_dict[element_id] = _build_relation(
            attrib, tag_dict, member_list, incoming_visible
        )
        return

    merged_attrib, merged_tags, merged_visible = _merge_complementary_data(
        existing=existing,
        existing_attrib=_extract_model_attrib(existing),
        incoming_attrib=attrib,
        incoming_tags=tag_dict,
        incoming_visible=incoming_visible,
        incoming_is_primary=incoming_is_primary,
    )
    primary_members = member_list if incoming_is_primary else existing.members
    secondary_members = (
        existing.members if incoming_is_primary else member_list
    )
    merged_members = _clone_members(
        primary_members if primary_members else secondary_members
    )
    relation_dict[element_id] = _build_relation(
        merged_attrib, merged_tags, merged_members, merged_visible
    )
