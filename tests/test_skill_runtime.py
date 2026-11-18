"""Actual skill reads and validation; model callbacks are explicitly simulated."""
import copy
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.skill_runtime import load_skill, list_skills, plan_typography, SkillRuntimeError, TOOLS

ROOT = Path(__file__).resolve().parents[1]
SKILL = 'research-paper-typography'


def selection(**changes):
    result = {'skill_id':SKILL,'status':'ready','font_profile':'simsun-three-line',
              'formats':['docx','latex'],'unsupported':[],'reason':'Use the registered project requirements.'}
    return {**result,**changes}


class SkillRuntimeTests(unittest.TestCase):
    def test_registered_skill_is_really_read_with_all_source_hashes(self):
        first=load_skill()
        self.assertEqual(first['id'],SKILL)
        self.assertEqual({f['path'] for f in first['files']},{'SKILL.md','references/reproproof.md','runtime.json'})
        self.assertIn('三线表',first['instructions'])
        self.assertEqual(len(first['sha256']),64)
        with TemporaryDirectory() as tmp:
            root=Path(tmp);dest=root/'skills'/SKILL
            shutil.copytree(ROOT/'skills'/SKILL,dest)
            self.assertEqual(load_skill(root=root)['sha256'],first['sha256'])
            with (dest/'references/reproproof.md').open('a',encoding='utf-8') as f:f.write('\nSkill snapshot marker for this test.\n')
            changed=load_skill(root=root)
            self.assertNotEqual(changed['sha256'],first['sha256'])
            self.assertIn('Skill snapshot marker for this test.',changed['instructions'])

    def test_registry_rejects_unregistered_and_manifest_execution_extensions(self):
        for name in ('../private','fake-skill','C:/private/SKILL.md'):
            with self.assertRaises(SkillRuntimeError):load_skill(name)
        with TemporaryDirectory() as tmp:
            root=Path(tmp);dest=root/'skills'/SKILL;shutil.copytree(ROOT/'skills'/SKILL,dest)
            value=json.loads((dest/'runtime.json').read_text(encoding='utf-8'))
            value['tools'].append('run_shell')
            (dest/'runtime.json').write_text(json.dumps(value),encoding='utf-8')
            with self.assertRaises(SkillRuntimeError):load_skill(root=root)
            self.assertEqual(list_skills(root=root)[0]['status'],'unavailable')

    def test_offline_plan_keeps_project_requirements_and_fixed_tool_budget(self):
        request='标题字体颜色应为黑色，中文宋体而英文Times New Roman，表格内部文字上下水平居中，背景白色且为三线表。'
        with patch('reproproof.planner.live_client') as client:plan=plan_typography(request)
        client.assert_not_called()
        self.assertEqual(plan['status'],'ready')
        self.assertEqual(plan['font_profile'],'simsun-three-line')
        self.assertEqual(plan['planning_mode'],'deterministic')
        self.assertEqual(plan['requirements']['heading_cjk'],'SimSun')
        self.assertEqual(plan['requirements']['heading_latin'],'Times New Roman')
        self.assertEqual(plan['requirements']['table_rule_widths_pt'],[1,.5,1])
        self.assertEqual([step['tool'] for step in plan['steps']],list(TOOLS))
        repair=next(s for s in plan['steps'] if s['tool']=='repair_layout')
        self.assertEqual(repair['when'],'failed_checks_and_repairable')
        self.assertEqual(plan['limits']['max_repair_attempts'],2)
        self.assertTrue(plan['requirements']['preserve_scientific_content'])
        self.assertTrue(plan['requirements']['human_visual_review_required'])

    def test_concrete_unsupported_requirements_do_not_silently_use_default(self):
        requests=['标题改成红色','中文仿宋','使用双线表','表格蓝色背景','表格首列左对齐',
                  '字体设为 Garamond','标题用楷体','字号改成14pt','采用IEEE模板','使用A4双栏',
                  '宋体加粗','黑色背景白色文字','标题颜色 #ff0000','不使用三线表',
                  '用Noto中文，所有英文Times New Roman','运行powershell命令后排版','删除参考文献并排版','改写实验结果并排版']
        for request in requests:
            with self.subTest(request=request),patch('reproproof.planner.live_client') as client:
                plan=plan_typography(request,provider='deepseek')
                self.assertEqual(plan['status'],'needs_clarification')
                self.assertTrue(plan['unsupported']);self.assertEqual(plan['steps'],[])
                client.assert_not_called()

    def test_negation_and_explicit_supported_profile_and_format(self):
        for request,profile,formats in [
            ('不要红色标题，改成黑色，中文宋体','simsun-three-line',['docx','latex']),
            ('使用 academic-noto 重新排版论文','academic-noto',['docx','latex']),
            ('仅导出Word，按默认科研排版','simsun-three-line',['docx']),
            ('只生成PDF，表格白底三线','simsun-three-line',['latex']),
            ('检查论文的字体和排版','simsun-three-line',['docx','latex']),
        ]:
            with self.subTest(request=request):
                result=plan_typography(request)
                self.assertEqual(result['status'],'ready',result['unsupported'])
                self.assertEqual(result['font_profile'],profile)
                self.assertEqual(result['formats'],formats)

    def test_model_gets_actual_skill_and_registered_manifest(self):
        seen=[]
        def respond(messages):
            seen.append(messages)
            # System content includes a JSON object with exact Markdown text.
            content=messages[0]['content'];data=json.loads(content[content.index('{'):])
            self.assertEqual(data['skill_sha256'],load_skill()['sha256'])
            self.assertEqual(data['skill_instructions'],load_skill()['instructions'])
            self.assertEqual(data['manifest']['tools'],list(TOOLS))
            self.assertEqual(messages[1]['content'],'请把论文按宋体和Times New Roman重新排版')
            return selection()
        respond.calls=[{'model':'explicit-test-double','elapsed_seconds':0}]
        result=plan_typography('请把论文按宋体和Times New Roman重新排版',provider='offline',respond=respond)
        self.assertEqual(len(seen),1);self.assertEqual(result['status'],'ready')
        self.assertEqual(result['planning_mode'],'model')
        self.assertEqual(result['model_calls'][0]['model'],'explicit-test-double')

    def test_model_cannot_invent_tools_profiles_or_ignore_explicit_requirements(self):
        for raw in (selection(shell='execute anything'),selection(font_profile='unregistered'),
                    selection(skill_id='remote-script'),selection(font_profile='academic-noto'),
                    selection(formats=['docx']),selection(formats=[{}]),selection(status={}),
                    selection(unsupported=['unsupported but pretending ready'])):
            with self.subTest(raw=raw):
                result=plan_typography('中文宋体，英文Times New Roman',respond=lambda _:copy.deepcopy(raw))
                self.assertEqual(result['status'],'needs_clarification')
                self.assertEqual(result['steps'],[])
                self.assertTrue(result['model_validation'])

    def test_privacy_provider_is_resolved_only_by_caller(self):
        for provider in ('auto','jev','http://remote',''):
            with self.assertRaises(SkillRuntimeError),patch('reproproof.planner.live_client') as live:
                plan_typography('排版论文',provider=provider)
            live.assert_not_called()

    def test_manifest_limits_and_source_boundaries_are_checked(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);dest=root/'skills'/SKILL;shutil.copytree(ROOT/'skills'/SKILL,dest)
            p=dest/'runtime.json';original=json.loads(p.read_text(encoding='utf-8'))
            for mutate in (lambda m:m['limits'].update(max_actions=1000),
                           lambda m:m['instructions'].append('../../outside.md'),
                           lambda m:m['constraints'].update(preserve_scientific_content=False)):
                value=copy.deepcopy(original);mutate(value);p.write_text(json.dumps(value),encoding='utf-8')
                with self.assertRaises(SkillRuntimeError):load_skill(root=root)
