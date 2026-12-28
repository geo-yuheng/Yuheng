import os
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET

current_dir = os.path.dirname(os.path.realpath(__file__))
src_dir = os.path.join(current_dir, "..", "src")
if src_dir not in sys.path:
    sys.path.append(src_dir)

import yuheng
from yuheng.component.type_constraint import Member
from yuheng.component.type_element import Node
from yuheng.method.parse import parse_node


class TestDuplicateElements(unittest.TestCase):
    def _load_xml(self, xml_text: str) -> yuheng.Carto:
        world = yuheng.Carto()
        world.read(mode="memory", text=xml_text)
        return world

    def test_issue_31_tagged_node_before_skeleton(self):
        xml_text = """<?xml version="1.0" encoding="UTF-8"?>
        <osm version="0.6" generator="Overpass API">
          <node id="1001" lat="39.9042" lon="116.4074">
            <tag k="highway" v="traffic_signals"/>
            <tag k="crossing" v="yes"/>
          </node>
          <way id="2001">
            <nd ref="1001"/>
            <nd ref="1002"/>
            <tag k="highway" v="primary"/>
          </way>
          <node id="1001" lat="39.9042" lon="116.4074"/>
          <node id="1002" lat="39.9050" lon="116.4080"/>
        </osm>
        """
        world = self._load_xml(xml_text)

        self.assertEqual(len(world.node_dict), 2)
        node = world.node_dict[1001]
        self.assertEqual(
            node.tags,
            {"highway": "traffic_signals", "crossing": "yes"},
        )
        self.assertEqual(node.lat, 39.9042)
        self.assertEqual(node.lon, 116.4074)
        self.assertIsNone(node.action)
        self.assertFalse(node.has_diff())

    def test_skeleton_node_before_tagged_node(self):
        xml_text = """<?xml version="1.0" encoding="UTF-8"?>
        <osm version="0.6" generator="Overpass API">
          <node id="1001" lat="39.9042" lon="116.4074"/>
          <node id="1001" lat="39.9042" lon="116.4074">
            <tag k="amenity" v="cafe"/>
            <tag k="name" v="Corner Cafe"/>
          </node>
        </osm>
        """
        world = self._load_xml(xml_text)

        node = world.node_dict[1001]
        self.assertEqual(
            node.tags,
            {"amenity": "cafe", "name": "Corner Cafe"},
        )
        self.assertEqual(node.lat, 39.9042)
        self.assertEqual(node.lon, 116.4074)
        self.assertIsNone(node.action)
        self.assertFalse(node.has_diff())

    def test_coordless_node_does_not_poison_action_or_mutate_element(self):
        # 正序：带坐标与 tag 的节点在前，无坐标 stub 在后
        stub_after = ET.fromstring('<node id="3001"/>')
        full_first = ET.fromstring(
            '<node id="3001" lat="31.2304" lon="121.4737">'
            '<tag k="name" v="Bund"/></node>'
        )
        node_dict_forward = {}
        parse_node(node_dict_forward, full_first)
        parse_node(node_dict_forward, stub_after)
        self.assertNotIn("action", stub_after.attrib)
        node_forward = node_dict_forward[3001]
        self.assertEqual(node_forward.lat, 31.2304)
        self.assertEqual(node_forward.lon, 121.4737)
        self.assertEqual(node_forward.tags, {"name": "Bund"})
        self.assertIsNone(node_forward.action)
        self.assertFalse(node_forward.has_diff())

        # 反序：无坐标 stub 在前，带坐标与 tag 的节点在后
        stub_first = ET.fromstring('<node id="3001"/>')
        full_after = ET.fromstring(
            '<node id="3001" lat="31.2304" lon="121.4737">'
            '<tag k="name" v="Bund"/></node>'
        )
        node_dict_reverse = {}
        parse_node(node_dict_reverse, stub_first)
        self.assertNotIn("action", stub_first.attrib)
        parse_node(node_dict_reverse, full_after)
        node_reverse = node_dict_reverse[3001]
        self.assertEqual(node_reverse.lat, 31.2304)
        self.assertEqual(node_reverse.lon, 121.4737)
        self.assertEqual(node_reverse.tags, {"name": "Bund"})
        self.assertIsNone(node_reverse.action)
        self.assertFalse(node_reverse.has_diff())

    def test_zero_coordinates_and_zero_int_metadata_preserved(self):
        xml_text = """<?xml version="1.0" encoding="UTF-8"?>
        <osm version="0.6">
          <node id="3002" lat="0.0" lon="0.0" version="0" uid="0" changeset="0">
            <tag k="name" v="Null Island"/>
          </node>
          <node id="3002"/>
        </osm>
        """
        world = self._load_xml(xml_text)
        node = world.node_dict[3002]
        self.assertEqual(node.lat, 0.0)
        self.assertEqual(node.lon, 0.0)
        self.assertEqual(node.version, 0)
        self.assertEqual(node.uid, 0)
        self.assertEqual(node.changeset, 0)
        self.assertIsNone(node.action)
        self.assertEqual(node.tags, {"name": "Null Island"})
        self.assertFalse(node.has_diff())

        # 反序（无坐标节点在前，0 坐标节点在后）
        xml_reverse = """<?xml version="1.0" encoding="UTF-8"?>
        <osm version="0.6">
          <node id="3002"/>
          <node id="3002" lat="0.0" lon="0.0" version="0" uid="0" changeset="0">
            <tag k="name" v="Null Island"/>
          </node>
        </osm>
        """
        world_reverse = self._load_xml(xml_reverse)
        node_reverse = world_reverse.node_dict[3002]
        self.assertEqual(node_reverse.lat, 0.0)
        self.assertEqual(node_reverse.lon, 0.0)
        self.assertEqual(node_reverse.version, 0)
        self.assertEqual(node_reverse.uid, 0)
        self.assertEqual(node_reverse.changeset, 0)
        self.assertIsNone(node_reverse.action)
        self.assertEqual(node_reverse.tags, {"name": "Null Island"})
        self.assertFalse(node_reverse.has_diff())

    def test_complementary_metadata_and_tags_same_version_policy(self):
        # 同版本（此处均为 version=3）合并策略：
        # - 互补元数据与互补 tag 互相补全；
        # - 同 key 且旧值为空时，由新值补全；
        # - 同 key 且两者均为非空冲突值时，保留先出现（primary）的值。
        xml_text = """<?xml version="1.0" encoding="UTF-8"?>
        <osm version="0.6">
          <node id="4001" lat="30.0" lon="120.0" version="3" timestamp="2024-01-01T00:00:00Z" uid="10">
            <tag k="name" v=""/>
            <tag k="tourism" v="attraction"/>
            <tag k="conflict" v="first"/>
          </node>
          <node id="4001" version="3" changeset="999" user="mapper" action="modify">
            <tag k="name" v="West Lake"/>
            <tag k="wikidata" v="Q210233"/>
            <tag k="conflict" v="second"/>
          </node>
        </osm>
        """
        world = self._load_xml(xml_text)
        node = world.node_dict[4001]
        self.assertEqual(node.lat, 30.0)
        self.assertEqual(node.lon, 120.0)
        self.assertEqual(node.version, 3)
        self.assertEqual(node.timestamp, "2024-01-01T00:00:00Z")
        self.assertEqual(node.uid, 10)
        self.assertEqual(node.changeset, 999)
        self.assertEqual(node.user, "mapper")
        self.assertEqual(node.action, "modify")
        self.assertEqual(
            node.tags,
            {
                "name": "West Lake",
                "tourism": "attraction",
                "wikidata": "Q210233",
                "conflict": "first",
            },
        )
        self.assertFalse(node.has_diff())

    def test_versioned_and_unversioned_merge_is_order_independent(self):
        meta = (
            '<node id="4002" lat="35.0" lon="135.0" version="5" '
            'timestamp="2025-02-01T00:00:00Z" changeset="12345" uid="77" user="alice">'
            '<tag k="amenity" v="restaurant"/>'
            '<tag k="name" v="Meta Name"/></node>'
        )
        body = (
            '<node id="4002" lat="35.0" lon="135.0">'
            '<tag k="name" v="Body Name"/>'
            '<tag k="cuisine" v="ramen"/></node>'
        )
        skel = '<node id="4002" lat="35.0" lon="135.0"/>'

        for xml_body in (meta + body + skel, skel + body + meta):
            world = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{xml_body}</osm>'
            )
            node = world.node_dict[4002]
            self.assertEqual(node.version, 5)
            self.assertEqual(node.user, "alice")
            self.assertEqual(node.uid, 77)
            self.assertEqual(node.changeset, 12345)
            self.assertEqual(node.timestamp, "2025-02-01T00:00:00Z")
            self.assertEqual(
                node.tags,
                {
                    "amenity": "restaurant",
                    "name": "Meta Name",
                    "cuisine": "ramen",
                },
            )
            self.assertFalse(node.has_diff())

    def test_empty_numeric_attributes_do_not_crash_first_or_merge(self):
        # 第二条记录含空数字属性
        xml_second_empty = """<?xml version="1.0" encoding="UTF-8"?>
        <osm version="0.6">
          <node id="4003" lat="10.0" lon="20.0" version="2" uid="5" changeset="8"/>
          <node id="4003" version="" uid="" changeset="" user="bob">
            <tag k="note" v="ok"/>
          </node>
        </osm>
        """
        world = self._load_xml(xml_second_empty)
        node = world.node_dict[4003]
        self.assertEqual(node.version, 2)
        self.assertEqual(node.uid, 5)
        self.assertEqual(node.changeset, 8)
        self.assertEqual(node.user, "bob")
        self.assertEqual(node.tags, {"note": "ok"})
        self.assertFalse(node.has_diff())

        # 首条（含独立首条与后续重复）即含空数字属性，覆盖 Node/Way/Relation，不抛 ValueError
        xml_first_empty = """<?xml version="1.0" encoding="UTF-8"?>
        <osm version="0.6">
          <node id="4011" lat="10.0" lon="20.0" version="" uid="" changeset="" user="solo_n">
            <tag k="name" v="FirstEmptyNode"/>
          </node>
          <way id="4012" version="" uid="" changeset="" user="solo_w">
            <nd ref="4011"/>
            <tag k="highway" v="path"/>
          </way>
          <relation id="4013" version="" uid="" changeset="" user="solo_r">
            <member type="way" ref="4012" role="outer"/>
            <tag k="type" v="route"/>
          </relation>
          <node id="4014" lat="11.0" lon="21.0" version="" uid="" changeset="">
            <tag k="k1" v="v1"/>
          </node>
          <node id="4014" lat="11.0" lon="21.0" version="3" uid="9" changeset="100">
            <tag k="k2" v="v2"/>
          </node>
        </osm>
        """
        world_first = self._load_xml(xml_first_empty)
        n = world_first.node_dict[4011]
        self.assertIsNone(n.version)
        self.assertIsNone(n.uid)
        self.assertIsNone(n.changeset)
        self.assertEqual(n.user, "solo_n")
        self.assertEqual(n.tags, {"name": "FirstEmptyNode"})
        self.assertFalse(n.has_diff())

        w = world_first.way_dict[4012]
        self.assertIsNone(w.version)
        self.assertIsNone(w.uid)
        self.assertIsNone(w.changeset)
        self.assertEqual(w.nds, [4011])
        self.assertFalse(w.has_diff())

        r = world_first.relation_dict[4013]
        self.assertIsNone(r.version)
        self.assertIsNone(r.uid)
        self.assertIsNone(r.changeset)
        self.assertEqual(len(r.members), 1)
        self.assertFalse(r.has_diff())

        n_merged = world_first.node_dict[4014]
        self.assertEqual(n_merged.version, 3)
        self.assertEqual(n_merged.uid, 9)
        self.assertEqual(n_merged.changeset, 100)
        self.assertEqual(n_merged.tags, {"k1": "v1", "k2": "v2"})
        self.assertFalse(n_merged.has_diff())

    def test_preserve_explicit_false_visible_flag(self):
        node_dict = {
            4004: Node(
                attrib={
                    "id": "4004",
                    "lat": "1.0",
                    "lon": "2.0",
                    "version": "2",
                    "visible": "",
                },
                tag_dict={"name": "Hidden"},
            )
        }
        self.assertFalse(node_dict[4004].visible)
        parse_node(
            node_dict,
            ET.fromstring('<node id="4004" lat="1.0" lon="2.0"/>'),
        )
        self.assertFalse(node_dict[4004].visible)
        self.assertFalse(node_dict[4004].has_diff())

    def test_higher_version_node_takes_precedence_in_both_orders(self):
        v1 = (
            '<node id="5001" lat="1.0" lon="1.0" version="1" action="modify" '
            'timestamp="2020-01-01T00:00:00Z" user="old_user">'
            '<tag k="name" v="Old"/><tag k="obsolete" v="yes"/></node>'
        )
        v2 = (
            '<node id="5001" lat="2.0" lon="3.0" version="2" '
            'timestamp="2024-01-01T00:00:00Z" user="new_user">'
            '<tag k="name" v="New"/></node>'
        )

        for ordered in (v1 + v2, v2 + v1):
            world = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            node = world.node_dict[5001]
            self.assertEqual(node.version, 2)
            self.assertEqual(node.lat, 2.0)
            self.assertEqual(node.lon, 3.0)
            self.assertEqual(node.timestamp, "2024-01-01T00:00:00Z")
            self.assertEqual(node.user, "new_user")
            self.assertIsNone(node.action)
            # 明确高版本且非空 tags 时，不复活低版本已删除的 obsolete tag。
            self.assertEqual(node.tags, {"name": "New"})
            self.assertFalse(node.has_diff())

    def test_higher_version_skeleton_node_does_not_inherit_old_tags_or_metadata(
        self,
    ):
        v1 = (
            '<node id="5002" lat="1.0" lon="1.0" version="1" uid="10" '
            'user="old_user" timestamp="2020-01-01T00:00:00Z" changeset="100">'
            '<tag k="amenity" v="bank"/></node>'
        )
        v2_skel = '<node id="5002" lat="2.0" lon="2.0" version="2"/>'

        for ordered in (v1 + v2_skel, v2_skel + v1):
            world = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            node = world.node_dict[5002]
            self.assertEqual(node.version, 2)
            self.assertEqual(node.lat, 2.0)
            self.assertEqual(node.lon, 2.0)
            self.assertEqual(node.tags, {})
            self.assertIsNone(node.uid)
            self.assertIsNone(node.user)
            self.assertIsNone(node.timestamp)
            self.assertIsNone(node.changeset)
            self.assertIsNone(node.action)
            self.assertFalse(node.has_diff())

    def test_cross_version_metadata_never_mixes_across_versions(self):
        # P1-1: v1 含完整元数据，v2 仅含 version + user，严格跨版本绝不把 v1 的 uid/timestamp/changeset/action 拼到 v2 上
        n_v1 = (
            '<node id="5010" lat="1.0" lon="1.0" version="1" uid="101" '
            'user="old_author" timestamp="2020-01-01T00:00:00Z" '
            'changeset="1001" action="modify">'
            '<tag k="name" v="OldNode"/><tag k="legacy" v="1"/></node>'
        )
        n_v2 = (
            '<node id="5010" lat="2.0" lon="3.0" version="2" user="new_author">'
            '<tag k="name" v="NewNode"/></node>'
        )
        for ordered in (n_v1 + n_v2, n_v2 + n_v1):
            world = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            node = world.node_dict[5010]
            self.assertEqual(node.version, 2)
            self.assertEqual(node.user, "new_author")
            self.assertIsNone(node.uid)
            self.assertIsNone(node.timestamp)
            self.assertIsNone(node.changeset)
            self.assertIsNone(node.action)
            self.assertEqual(node.lat, 2.0)
            self.assertEqual(node.lon, 3.0)
            self.assertEqual(node.tags, {"name": "NewNode"})
            self.assertFalse(node.has_diff())

        w_v1 = (
            '<way id="5011" version="1" uid="201" user="old_w" '
            'timestamp="2020-02-01T00:00:00Z" changeset="2001" action="modify">'
            '<nd ref="1"/><nd ref="2"/><tag k="highway" v="track"/></way>'
        )
        w_v2 = '<way id="5011" version="2" user="new_w"/>'
        for ordered in (w_v1 + w_v2, w_v2 + w_v1):
            world = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            way = world.way_dict[5011]
            self.assertEqual(way.version, 2)
            self.assertEqual(way.user, "new_w")
            self.assertIsNone(way.uid)
            self.assertIsNone(way.timestamp)
            self.assertIsNone(way.changeset)
            self.assertIsNone(way.action)
            self.assertEqual(way.nds, [])
            self.assertEqual(way.tags, {})
            self.assertFalse(way.has_diff())

        r_v1 = (
            '<relation id="5012" version="1" uid="301" user="old_r" '
            'timestamp="2020-03-01T00:00:00Z" changeset="3001" action="modify">'
            '<member type="way" ref="1" role="outer"/>'
            '<tag k="type" v="route"/></relation>'
        )
        r_v2 = '<relation id="5012" version="2" user="new_r"/>'
        for ordered in (r_v1 + r_v2, r_v2 + r_v1):
            world = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            rel = world.relation_dict[5012]
            self.assertEqual(rel.version, 2)
            self.assertEqual(rel.user, "new_r")
            self.assertIsNone(rel.uid)
            self.assertIsNone(rel.timestamp)
            self.assertIsNone(rel.changeset)
            self.assertIsNone(rel.action)
            self.assertEqual(rel.members, [])
            self.assertEqual(rel.tags, {})
            self.assertFalse(rel.has_diff())

    def test_three_record_cross_version_sequences_for_node_way_relation(self):
        # P1-2: 三条记录（v1 完整 -> v2 骨架 -> v2 完整 与 v2 完整 -> v2 骨架 -> v1 完整 等排列）
        # 严格保持顺序无关，v2 骨架不会继承 v1 旧数据而阻断后续真正的 v2 完整记录。
        n_v1_full = (
            '<node id="5101" lat="1.0" lon="1.0" version="1" uid="11" '
            'user="v1_user" timestamp="2020-01-01T00:00:00Z" changeset="111">'
            '<tag k="name" v="V1Node"/><tag k="v1_only" v="stale"/></node>'
        )
        n_v2_skel = '<node id="5101" lat="2.0" lon="2.0" version="2"/>'
        n_v2_full = (
            '<node id="5101" lat="2.0" lon="2.0" version="2" uid="22" '
            'user="v2_user" timestamp="2024-01-01T00:00:00Z" changeset="222">'
            '<tag k="name" v="V2Node"/></node>'
        )

        for ordered in (
            n_v1_full + n_v2_skel + n_v2_full,
            n_v2_full + n_v2_skel + n_v1_full,
            n_v2_skel + n_v1_full + n_v2_full,
        ):
            world = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            node = world.node_dict[5101]
            self.assertEqual(node.version, 2)
            self.assertEqual(node.lat, 2.0)
            self.assertEqual(node.lon, 2.0)
            self.assertEqual(node.uid, 22)
            self.assertEqual(node.user, "v2_user")
            self.assertEqual(node.timestamp, "2024-01-01T00:00:00Z")
            self.assertEqual(node.changeset, 222)
            self.assertEqual(node.tags, {"name": "V2Node"})
            self.assertFalse(node.has_diff())

        w_v1_full = (
            '<way id="5102" version="1" uid="11" user="v1_user" '
            'timestamp="2020-01-01T00:00:00Z" changeset="111">'
            '<nd ref="1"/><nd ref="2"/>'
            '<tag k="highway" v="track"/><tag k="v1_only" v="stale"/></way>'
        )
        w_v2_skel = '<way id="5102" version="2"/>'
        w_v2_full = (
            '<way id="5102" version="2" uid="22" user="v2_user" '
            'timestamp="2024-01-01T00:00:00Z" changeset="222">'
            '<nd ref="3"/><nd ref="4"/>'
            '<tag k="highway" v="residential"/></way>'
        )

        for ordered in (
            w_v1_full + w_v2_skel + w_v2_full,
            w_v2_full + w_v2_skel + w_v1_full,
            w_v2_skel + w_v1_full + w_v2_full,
        ):
            world = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            way = world.way_dict[5102]
            self.assertEqual(way.version, 2)
            self.assertEqual(way.uid, 22)
            self.assertEqual(way.user, "v2_user")
            self.assertEqual(way.timestamp, "2024-01-01T00:00:00Z")
            self.assertEqual(way.changeset, 222)
            self.assertEqual(way.nds, [3, 4])
            self.assertEqual(way.tags, {"highway": "residential"})
            self.assertFalse(way.has_diff())

        r_v1_full = (
            '<relation id="5103" version="1" uid="11" user="v1_user" '
            'timestamp="2020-01-01T00:00:00Z" changeset="111">'
            '<member type="way" ref="1" role="outer"/>'
            '<tag k="type" v="route"/><tag k="v1_only" v="stale"/></relation>'
        )
        r_v2_skel = '<relation id="5103" version="2"/>'
        r_v2_full = (
            '<relation id="5103" version="2" uid="22" user="v2_user" '
            'timestamp="2024-01-01T00:00:00Z" changeset="222">'
            '<member type="way" ref="2" role="inner"/>'
            '<tag k="type" v="multipolygon"/></relation>'
        )

        for ordered in (
            r_v1_full + r_v2_skel + r_v2_full,
            r_v2_full + r_v2_skel + r_v1_full,
            r_v2_skel + r_v1_full + r_v2_full,
        ):
            world = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            rel = world.relation_dict[5103]
            self.assertEqual(rel.version, 2)
            self.assertEqual(rel.uid, 22)
            self.assertEqual(rel.user, "v2_user")
            self.assertEqual(rel.timestamp, "2024-01-01T00:00:00Z")
            self.assertEqual(rel.changeset, 222)
            self.assertEqual(
                [(m.type, m.ref, m.role) for m in rel.members],
                [("way", 2, "inner")],
            )
            self.assertEqual(rel.tags, {"type": "multipolygon"})
            self.assertFalse(rel.has_diff())

    def test_higher_version_deleted_node_does_not_resurrect_old_data(self):
        v1 = (
            '<node id="5003" lat="1.0" lon="1.0" version="1" user="alice">'
            '<tag k="name" v="Removed"/></node>'
        )
        v2_deleted = (
            '<node id="5003" version="2" action="delete" '
            'timestamp="2024-06-01T00:00:00Z"/>'
        )
        v2_coordless = (
            '<node id="5004" version="2" timestamp="2024-06-01T00:00:00Z"/>'
        )
        v1_for_5004 = (
            '<node id="5004" lat="1.0" lon="1.0" version="1" user="alice">'
            '<tag k="name" v="Redacted"/></node>'
        )

        for ordered in (v1 + v2_deleted, v2_deleted + v1):
            world = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            node = world.node_dict[5003]
            self.assertEqual(node.version, 2)
            self.assertEqual(node.action, "delete")
            self.assertEqual(node.tags, {})
            self.assertIsNone(node.user)
            self.assertFalse(hasattr(node, "lat"))
            self.assertFalse(hasattr(node, "lon"))

        for ordered in (v1_for_5004 + v2_coordless, v2_coordless + v1_for_5004):
            world = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            node = world.node_dict[5004]
            self.assertEqual(node.version, 2)
            # Node.__init__ 在 super().__init__ 之后才写 attrib["action"] = "delete"，
            # 所以 standalone 解析无 action 且无坐标节点时 self.action 保持 None。
            self.assertIsNone(node.action)
            self.assertEqual(node.tags, {})
            self.assertFalse(hasattr(node, "lat"))
            self.assertFalse(hasattr(node, "lon"))

    def test_duplicate_node_idempotent_on_repeated_reads(self):
        xml_part_1 = """<?xml version="1.0" encoding="UTF-8"?>
        <osm version="0.6">
          <node id="6001" lat="22.5" lon="114.0">
            <tag k="name" v="Station"/>
          </node>
        </osm>
        """
        xml_part_2 = """<?xml version="1.0" encoding="UTF-8"?>
        <osm version="0.6">
          <node id="6001" lat="22.5" lon="114.0"/>
        </osm>
        """
        world = yuheng.Carto()
        world.read(mode="memory", text=xml_part_1)
        world.read(mode="memory", text=xml_part_2)
        world.read(mode="memory", text=xml_part_2)

        node = world.node_dict[6001]
        self.assertEqual(node.tags, {"name": "Station"})
        self.assertEqual(node.lat, 22.5)
        self.assertEqual(node.lon, 114.0)
        self.assertFalse(node.has_diff())

    def test_duplicate_way_preserves_nds_tags_and_metadata(self):
        full = (
            '<way id="7001" version="4" user="bob" uid="22" '
            'changeset="333" timestamp="2023-05-01T00:00:00Z">'
            '<nd ref="1"/><nd ref="2"/><nd ref="3"/>'
            '<tag k="highway" v="secondary"/><tag k="name" v="Main Rd"/></way>'
        )
        skel_with_nds = '<way id="7001"><nd ref="1"/><nd ref="2"/><nd ref="3"/></way>'
        tags_only = '<way id="7001"><tag k="maxspeed" v="50"/></way>'
        stub = '<way id="7001"/>'

        for ordered in (
            full + skel_with_nds + tags_only + stub,
            stub + skel_with_nds + tags_only + full,
        ):
            world = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            way = world.way_dict[7001]
            self.assertEqual(way.nds, [1, 2, 3])
            self.assertEqual(way.version, 4)
            self.assertEqual(way.user, "bob")
            self.assertEqual(way.uid, 22)
            self.assertEqual(way.changeset, 333)
            self.assertEqual(
                way.tags,
                {
                    "highway": "secondary",
                    "name": "Main Rd",
                    "maxspeed": "50",
                },
            )
            self.assertFalse(way.has_diff())

        # 高版本 Way 优先；高版本已删除 Way 不复活旧 nds/tags
        w1 = (
            '<way id="7002" version="1"><nd ref="1"/><nd ref="2"/>'
            '<tag k="highway" v="track"/></way>'
        )
        w2 = (
            '<way id="7002" version="2"><nd ref="1"/><nd ref="2"/><nd ref="4"/>'
            '<tag k="highway" v="residential"/></way>'
        )
        for ordered in (w1 + w2, w2 + w1):
            world = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            way = world.way_dict[7002]
            self.assertEqual(way.version, 2)
            self.assertEqual(way.nds, [1, 2, 4])
            self.assertEqual(way.tags, {"highway": "residential"})
            self.assertFalse(way.has_diff())

        w2_del = '<way id="7002" version="2" action="delete"/>'
        for ordered in (w1 + w2_del, w2_del + w1):
            world = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            way = world.way_dict[7002]
            self.assertEqual(way.version, 2)
            self.assertEqual(way.action, "delete")
            self.assertEqual(way.nds, [])
            self.assertEqual(way.tags, {})
            self.assertFalse(way.has_diff())

    def test_duplicate_relation_preserves_members_tags_and_metadata(self):
        full = (
            '<relation id="8001" version="7" user="carol" uid="33" '
            'changeset="444" timestamp="2023-08-01T00:00:00Z">'
            '<member type="way" ref="7001" role="outer"/>'
            '<member type="node" ref="1001" role="label"/>'
            '<tag k="type" v="multipolygon"/><tag k="name" v="Central Park"/></relation>'
        )
        skel_with_members = (
            '<relation id="8001">'
            '<member type="way" ref="7001" role="outer"/>'
            '<member type="node" ref="1001" role="label"/></relation>'
        )
        tags_only = '<relation id="8001"><tag k="leisure" v="park"/></relation>'
        stub = '<relation id="8001"/>'

        for ordered in (
            full + skel_with_members + tags_only + stub,
            stub + skel_with_members + tags_only + full,
        ):
            world = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            rel = world.relation_dict[8001]
            self.assertEqual(
                [(m.type, m.ref, m.role) for m in rel.members],
                [("way", 7001, "outer"), ("node", 1001, "label")],
            )
            self.assertEqual(rel.version, 7)
            self.assertEqual(rel.user, "carol")
            self.assertEqual(rel.uid, 33)
            self.assertEqual(rel.changeset, 444)
            self.assertEqual(
                rel.tags,
                {
                    "type": "multipolygon",
                    "name": "Central Park",
                    "leisure": "park",
                },
            )
            self.assertFalse(rel.has_diff())

        # 验证高版本已删除 Relation 不复活旧 members/tags，且克隆后无虚假 diff
        r1 = (
            '<relation id="8002" version="1">'
            '<member type="way" ref="1" role="outer"/>'
            '<tag k="type" v="route"/></relation>'
        )
        r2_del = '<relation id="8002" version="2" action="delete"/>'
        for ordered in (r1 + r2_del, r2_del + r1):
            world = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            rel = world.relation_dict[8002]
            self.assertEqual(rel.version, 2)
            self.assertEqual(rel.action, "delete")
            self.assertEqual(rel.members, [])
            self.assertEqual(rel.tags, {})
            self.assertFalse(rel.has_diff())

    def test_end_to_end_file_load_and_export_roundtrip(self):
        xml_text = """<?xml version="1.0" encoding="UTF-8"?>
        <osm version="0.6" generator="Overpass API">
          <node id="9001" lat="39.9100" lon="116.4000" version="2" user="dev">
            <tag k="name" v="Gate A"/>
            <tag k="barrier" v="gate"/>
          </node>
          <way id="9002" version="1">
            <nd ref="9001"/>
            <tag k="highway" v="footway"/>
          </way>
          <node id="9001" lat="39.9100" lon="116.4000"/>
          <way id="9002"><nd ref="9001"/></way>
        </osm>
        """
        with tempfile.TemporaryDirectory() as tmp_dir:
            input_path = os.path.join(tmp_dir, "overpass_combined.osm")
            output_path = os.path.join(tmp_dir, "exported.osm")
            with open(input_path, "w", encoding="utf-8") as f:
                f.write(xml_text)

            world = yuheng.Carto()
            world.read(mode="file", file_path=input_path)
            self.assertEqual(
                world.node_dict[9001].tags,
                {"name": "Gate A", "barrier": "gate"},
            )
            self.assertEqual(world.node_dict[9001].version, 2)
            self.assertEqual(world.node_dict[9001].user, "dev")
            self.assertFalse(world.node_dict[9001].has_diff())
            self.assertEqual(world.way_dict[9002].tags, {"highway": "footway"})
            self.assertEqual(world.way_dict[9002].nds, [9001])
            self.assertFalse(world.way_dict[9002].has_diff())

            world.write(mode="file", file_path=output_path)
            reloaded = yuheng.Carto()
            reloaded.read(mode="file", file_path=output_path)
            self.assertEqual(
                reloaded.node_dict[9001].tags,
                {"name": "Gate A", "barrier": "gate"},
            )
            self.assertEqual(reloaded.way_dict[9002].tags, {"highway": "footway"})
            self.assertIsNone(reloaded.node_dict[9001].action)
            self.assertFalse(reloaded.node_dict[9001].has_diff())

    def test_real_xml_visible_false_parsing_isolation_and_export(self):
        # P1-3: 真实 XML visible="false" / "FALSE" / "0" 解析为 False，且 write() 导出为 visible="false"
        xml_text = """<?xml version="1.0" encoding="UTF-8"?>
        <osm version="0.6">
          <node id="9101" lat="30.0" lon="120.0" version="2" visible="false"/>
          <node id="9102" lat="30.1" lon="120.1" version="1" visible="0"/>
          <node id="9103" lat="30.2" lon="120.2" version="1" visible="TRUE"/>
          <way id="9104" version="2" visible="FALSE"/>
          <relation id="9105" version="2" visible="false"/>
        </osm>
        """
        world = self._load_xml(xml_text)
        self.assertIs(world.node_dict[9101].visible, False)
        self.assertIs(world.node_dict[9102].visible, False)
        self.assertIs(world.node_dict[9103].visible, True)
        self.assertIs(world.way_dict[9104].visible, False)
        self.assertIs(world.relation_dict[9105].visible, False)

        with tempfile.TemporaryDirectory() as tmp_dir:
            output_path = os.path.join(tmp_dir, "visible_false.osm")
            world.write(mode="file", file_path=output_path)
            root = ET.parse(output_path).getroot()
            exported = {
                (elem.tag, int(elem.attrib["id"])): elem.attrib.get("visible")
                for elem in root
                if elem.tag in ("node", "way", "relation")
            }
            self.assertEqual(exported[("node", 9101)], "false")
            self.assertEqual(exported[("node", 9102)], "false")
            self.assertEqual(exported[("node", 9103)], "true")
            self.assertEqual(exported[("way", 9104)], "false")
            self.assertEqual(exported[("relation", 9105)], "false")

            reloaded = yuheng.Carto()
            reloaded.read(mode="file", file_path=output_path)
            self.assertIs(reloaded.node_dict[9101].visible, False)
            self.assertIs(reloaded.way_dict[9104].visible, False)
            self.assertIs(reloaded.relation_dict[9105].visible, False)

        # 高版本 visible="false" 绝不从低版本普通记录回填 tags/coords/nds/members
        n_v1 = (
            '<node id="9110" lat="1.0" lon="1.0" version="1" user="alice">'
            '<tag k="name" v="Alive"/></node>'
        )
        n_v2_hidden = '<node id="9110" version="2" visible="false"/>'
        for ordered in (n_v1 + n_v2_hidden, n_v2_hidden + n_v1):
            w = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            node = w.node_dict[9110]
            self.assertEqual(node.version, 2)
            self.assertIs(node.visible, False)
            self.assertEqual(node.tags, {})
            self.assertIsNone(node.user)
            self.assertFalse(hasattr(node, "lat"))
            self.assertFalse(hasattr(node, "lon"))

    def test_delete_and_invisible_isolation_across_versioned_and_unversioned(
        self,
    ):
        # 1) 无版本完整记录 + 有版本删除记录 (version=2 action="delete" 或 visible="false")：
        # 绝不回填旧 tags/lat/lon/nds/members（正反序对称）
        n_unver = (
            '<node id="9201" lat="31.0" lon="121.0">'
            '<tag k="name" v="OldNode"/></node>'
        )
        n_ver_del = '<node id="9201" version="2" action="delete"/>'
        for ordered in (n_unver + n_ver_del, n_ver_del + n_unver):
            w = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            node = w.node_dict[9201]
            self.assertEqual(node.version, 2)
            self.assertEqual(node.action, "delete")
            self.assertEqual(node.tags, {})
            self.assertFalse(hasattr(node, "lat"))
            self.assertFalse(hasattr(node, "lon"))

        w_unver = (
            '<way id="9202"><nd ref="1"/><nd ref="2"/>'
            '<tag k="highway" v="primary"/></way>'
        )
        w_ver_del = '<way id="9202" version="2" action="delete"/>'
        for ordered in (w_unver + w_ver_del, w_ver_del + w_unver):
            w = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            way = w.way_dict[9202]
            self.assertEqual(way.version, 2)
            self.assertEqual(way.action, "delete")
            self.assertEqual(way.nds, [])
            self.assertEqual(way.tags, {})
            self.assertFalse(way.has_diff())

        r_unver = (
            '<relation id="9203">'
            '<member type="way" ref="9202" role="outer"/>'
            '<tag k="type" v="multipolygon"/></relation>'
        )
        r_ver_hidden = '<relation id="9203" version="2" visible="false"/>'
        for ordered in (r_unver + r_ver_hidden, r_ver_hidden + r_unver):
            w = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            rel = w.relation_dict[9203]
            self.assertEqual(rel.version, 2)
            self.assertIs(rel.visible, False)
            self.assertEqual(rel.members, [])
            self.assertEqual(rel.tags, {})
            self.assertFalse(rel.has_diff())

        # 2) 有版本正常记录 + 无版本删除/不可见记录：明确以有版本正常记录为主，不被污染（正反序对称）
        n_ver_ok = (
            '<node id="9211" lat="31.0" lon="121.0" version="3" user="alice">'
            '<tag k="name" v="Alive"/></node>'
        )
        n_unver_del = '<node id="9211" action="delete"/>'
        n_unver_hid = '<node id="9211" visible="false"/>'
        for bad in (n_unver_del, n_unver_hid):
            for ordered in (n_ver_ok + bad, bad + n_ver_ok):
                w = self._load_xml(
                    f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
                )
                node = w.node_dict[9211]
                self.assertEqual(node.version, 3)
                self.assertEqual(node.user, "alice")
                self.assertEqual(node.lat, 31.0)
                self.assertEqual(node.lon, 121.0)
                self.assertIsNone(node.action)
                self.assertIs(node.visible, True)
                self.assertEqual(node.tags, {"name": "Alive"})
                self.assertFalse(node.has_diff())

        w_ver_ok = (
            '<way id="9212" version="3"><nd ref="10"/>'
            '<tag k="highway" v="secondary"/></way>'
        )
        w_unver_del = '<way id="9212" action="delete"/>'
        for ordered in (w_ver_ok + w_unver_del, w_unver_del + w_ver_ok):
            w = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            way = w.way_dict[9212]
            self.assertEqual(way.version, 3)
            self.assertIsNone(way.action)
            self.assertIs(way.visible, True)
            self.assertEqual(way.nds, [10])
            self.assertEqual(way.tags, {"highway": "secondary"})
            self.assertFalse(way.has_diff())

        # 3) 双方均无版本且一方为 action="delete" / visible="false"：保留删除/不可见态，不回填旧标签/成员
        n_u_ok = (
            '<node id="9221" lat="31.0" lon="121.0">'
            '<tag k="name" v="Stale"/></node>'
        )
        n_u_del = '<node id="9221" action="delete"/>'
        for ordered in (n_u_ok + n_u_del, n_u_del + n_u_ok):
            w = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            node = w.node_dict[9221]
            self.assertEqual(node.action, "delete")
            self.assertEqual(node.tags, {})
            self.assertFalse(hasattr(node, "lat"))
            self.assertFalse(hasattr(node, "lon"))

        w_u_ok = (
            '<way id="9222"><nd ref="1"/><tag k="highway" v="footway"/></way>'
        )
        w_u_del = '<way id="9222" action="delete"/>'
        for ordered in (w_u_ok + w_u_del, w_u_del + w_u_ok):
            w = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            way = w.way_dict[9222]
            self.assertEqual(way.action, "delete")
            self.assertEqual(way.nds, [])
            self.assertEqual(way.tags, {})
            self.assertFalse(way.has_diff())

        r_u_ok = (
            '<relation id="9223">'
            '<member type="node" ref="1" role="stop"/>'
            '<tag k="type" v="route"/></relation>'
        )
        r_u_del = '<relation id="9223" action="delete"/>'
        for ordered in (r_u_ok + r_u_del, r_u_del + r_u_ok):
            w = self._load_xml(
                f'<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">{ordered}</osm>'
            )
            rel = w.relation_dict[9223]
            self.assertEqual(rel.action, "delete")
            self.assertEqual(rel.members, [])
            self.assertEqual(rel.tags, {})
            self.assertFalse(rel.has_diff())

    def test_preserve_user_edit_diff_baseline_on_duplicate_read(self):
        # P2-3: 用户编辑 Node/Way/Relation 后再 read() 重复骨架/互补记录，保留真实编辑与 has_diff() 基线
        initial_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <osm version="0.6">
          <node id="9301" lat="39.9000" lon="116.4000" version="1">
            <tag k="name" v="OrigNode"/>
            <tag k="remove_me" v="yes"/>
          </node>
          <node id="9302" lat="39.9100" lon="116.4100" version="1">
            <tag k="name" v="MoveNode"/>
          </node>
          <node id="9303">
            <tag k="name" v="CoordlessNode"/>
          </node>
          <way id="9304" version="1">
            <nd ref="9301"/>
            <nd ref="9302"/>
            <tag k="highway" v="residential"/>
          </way>
          <relation id="9305" version="1">
            <member type="way" ref="9304" role="outer"/>
            <tag k="type" v="multipolygon"/>
          </relation>
          <relation id="9306" version="1">
            <member type="way" ref="9304" role="outer"/>
            <tag k="type" v="route"/>
          </relation>
        </osm>
        """
        world = self._load_xml(initial_xml)

        # 用户分别编辑三类要素
        n_tag = world.node_dict[9301]
        n_tag.tags["name"] = "EditedNode"
        del n_tag.tags["remove_me"]
        self.assertTrue(n_tag.has_diff())

        n_pos = world.node_dict[9302]
        n_pos.lat = 40.0000
        self.assertTrue(n_pos.has_diff())

        n_coordless = world.node_dict[9303]
        n_coordless.tags["name"] = "EditedCoordless"
        self.assertTrue(n_coordless.has_tag_diff())

        way = world.way_dict[9304]
        way.nds.append(9303)
        way.tags["highway"] = "primary"
        self.assertTrue(way.has_diff())

        rel_role = world.relation_dict[9305]
        rel_role.members[0].role = "inner"
        self.assertTrue(rel_role.has_diff())

        rel_list = world.relation_dict[9306]
        rel_list.members.append(Member(element_type="node", ref=9301, role="stop"))
        rel_list.tags["name"] = "EditedRoute"
        self.assertTrue(rel_list.has_diff())

        # 二次读取重复骨架与互补记录
        duplicate_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <osm version="0.6">
          <node id="9301" lat="39.9000" lon="116.4000" user="mapper">
            <tag k="name" v="OrigNode"/>
            <tag k="remove_me" v="yes"/>
            <tag k="extra" v="added_from_read"/>
          </node>
          <node id="9302" lat="39.9100" lon="116.4100"/>
          <node id="9303"/>
          <way id="9304"><nd ref="9301"/><nd ref="9302"/></way>
          <relation id="9305"><member type="way" ref="9304" role="outer"/></relation>
          <relation id="9306"/>
        </osm>
        """
        world.read(mode="memory", text=duplicate_xml)

        # 验证三类要素的编辑与 diff 基线全部完整保留
        self.assertIs(world.node_dict[9301], n_tag)
        self.assertEqual(
            n_tag.tags,
            {"name": "EditedNode", "extra": "added_from_read"},
        )
        self.assertEqual(n_tag.user, "mapper")
        self.assertTrue(n_tag.has_tag_diff())
        self.assertTrue(n_tag.has_diff())

        self.assertIs(world.node_dict[9302], n_pos)
        self.assertEqual(n_pos.lat, 40.0000)
        self.assertTrue(n_pos.has_diff())

        # 无坐标 Node 编辑后再次解析不抛 AttributeError 且保留标签 diff
        self.assertIs(world.node_dict[9303], n_coordless)
        self.assertEqual(n_coordless.tags, {"name": "EditedCoordless"})
        self.assertTrue(n_coordless.has_tag_diff())

        self.assertIs(world.way_dict[9304], way)
        self.assertEqual(way.nds, [9301, 9302, 9303])
        self.assertEqual(way.tags, {"highway": "primary"})
        self.assertTrue(way.has_diff())

        self.assertIs(world.relation_dict[9305], rel_role)
        self.assertEqual(rel_role.members[0].role, "inner")
        self.assertTrue(rel_role.has_diff())

        self.assertIs(world.relation_dict[9306], rel_list)
        self.assertEqual(len(rel_list.members), 2)
        self.assertEqual(rel_list.tags["name"], "EditedRoute")
        self.assertTrue(rel_list.has_diff())

        # 负 ID（如 JOSM 未上传新元素）在未手工编辑时仍正常互补合并，且保持 has_diff()=True、has_tag_diff()=False
        neg_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <osm version="0.6">
          <node id="-1" lat="39.9" lon="116.4"/>
          <node id="-1" lat="39.9" lon="116.4"><tag k="amenity" v="bench"/></node>
        </osm>
        """
        neg_world = self._load_xml(neg_xml)
        neg_node = neg_world.node_dict[-1]
        self.assertEqual(neg_node.tags, {"amenity": "bench"})
        self.assertTrue(neg_node.has_diff())
        self.assertFalse(neg_node.has_tag_diff())

    def test_user_added_empty_tag_and_coordless_node_coords_not_overwritten(self):
        # P2-3: 用户新增空值标签后，同版本重复记录的远端值不得覆盖用户编辑或重置 has_diff()
        initial_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <osm version="0.6">
          <node id="9401" version="1" lat="31.2" lon="121.5">
            <tag k="name" v="N"/>
          </node>
          <way id="9402" version="1">
            <nd ref="9401"/>
            <tag k="name" v="W"/>
          </way>
          <relation id="9403" version="1">
            <member type="way" ref="9402" role="outer"/>
            <tag k="name" v="R"/>
          </relation>
          <node id="9404" version="1"/>
        </osm>
        """
        world = self._load_xml(initial_xml)
        node = world.node_dict[9401]
        way = world.way_dict[9402]
        rel = world.relation_dict[9403]
        coordless = world.node_dict[9404]

        node.tags["note"] = ""
        way.tags["note"] = ""
        rel.tags["note"] = ""
        coordless.lat = 3.0
        coordless.lon = 4.0

        self.assertTrue(node.has_diff())
        self.assertTrue(way.has_diff())
        self.assertTrue(rel.has_diff())

        duplicate_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <osm version="0.6">
          <node id="9401" version="1" lat="31.2" lon="121.5">
            <tag k="note" v="remote"/>
          </node>
          <way id="9402" version="1">
            <nd ref="9401"/>
            <tag k="note" v="remote"/>
          </way>
          <relation id="9403" version="1">
            <member type="way" ref="9402" role="outer"/>
            <tag k="note" v="remote"/>
          </relation>
          <node id="9404" version="1"/>
        </osm>
        """
        world.read(mode="memory", text=duplicate_xml)

        for obj in (node, way, rel):
            self.assertEqual(obj.tags["note"], "")
            self.assertTrue(obj.has_tag_diff())
            self.assertTrue(obj.has_diff())

        self.assertIs(world.node_dict[9404], coordless)
        self.assertEqual((coordless.lat, coordless.lon), (3.0, 4.0))


if __name__ == "__main__":
    unittest.main()
