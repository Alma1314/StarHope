"""Opt-in practice-to-correction flow in a source-only disposable application."""
import os

import pytest
from test_preview_browser import browser  # Reuse the isolated app/browser fixture.
from starhope import __version__

pytestmark = pytest.mark.skipif(os.environ.get('STARHOPE_TEST_BROWSER') != '1', reason='opt-in actual browser regression')


def test_practice_shared_profile_report_and_normal_editor_correction(browser):
    assert browser.evaluate("fetch('/healthz').then(r=>r.json()).then(x=>x.ready)")
    assert browser.evaluate("fetch('/api/version').then(r=>r.json()).then(x=>x.current_version)") == __version__
    fixture = browser.evaluate(r'''(async () => {
        const owner = await fetch('/api/learning/default-learner', {method:'POST'}).then(r=>r.json());
        await fetch('/api/learning/learners/'+owner.id, {method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({...owner,auto_profile:false})});
        const payload=new FormData();
        Object.entries({content:'已知 $x=1$，求 $x+1$。\\begin{choices}\\item $1$\\item $2$\\item $3$\\item $4$\\end{choices}',
            answer_markdown:'答案 B；$x+1=2$。',subject:'物理',education_stage:'高中',subject_topics:'合成验证知识点',question_type:'single_choice',difficulty:'normal'}).forEach(([key,value])=>payload.append(key,value));
        const saved=await fetch('/api/questions',{method:'POST',body:payload}).then(r=>r.json());
        window.LearningIdentity.set(owner.id);
        return {owner:owner.id,question:saved.question.id};
    })()''')
    browser.command('click', '#appNavPractice')
    browser.command('wait', '--fn', "document.getElementById('practiceIdentity').textContent.includes('同步')")
    browser.command('select', '#practiceSubject', '物理')
    browser.command('wait', '--fn', "document.getElementById('practiceRecommendations').textContent.includes('合成') || document.querySelector('#practiceRecommendations button')")
    browser.command('click', '#practiceStart')
    browser.command('wait', '--fn', "!document.getElementById('practiceForm').hidden")
    assert browser.evaluate("document.getElementById('practiceReference').textContent") == ''
    browser.command('click', '#practiceChoices input[value="B"]')
    browser.command('click', '#practiceSubmit')
    browser.command('wait', '--fn', "!document.getElementById('practiceReview').hidden && !document.getElementById('practiceGrade').disabled")
    assert '答案 B' in browser.evaluate("document.getElementById('practiceReference').textContent")
    browser.command('select', '#practiceOutcome', 'incorrect')
    browser.command('click', '#practiceErrors input[value="calculation"]')
    browser.command('click', '#practiceGrade')
    browser.command('wait', '--fn', "document.getElementById('practiceProfile').textContent.includes('已核对 1')")
    owner = fixture['owner']
    assert browser.evaluate(f"fetch('/api/learning/learners/{owner}').then(r=>r.json()).then(x=>x.incorrect)") == 1
    browser.command('screenshot', '/tmp/starhope-practice-desktop.png')
    browser.command('click', '.practice-profile > button')
    browser.command('wait', '--fn', f"document.getElementById('learnerSelect').value === '{owner}' && !document.querySelector('[data-learning-panel=profile]').hidden")
    browser.command('click', '#appNavPractice')
    browser.command('click', '#practiceReport')
    browser.command('fill', '#questionReportDescription', '题干末句需要明确单位。')
    browser.command('click', '#questionReportSubmit')
    browser.command('wait', '--fn', "!document.getElementById('questionReportDialog').open")
    browser.command('click', '#appNavCorrections')
    browser.command('wait', '--fn', "!!document.querySelector('#correctionsList button')")
    browser.command('click', '#correctionsList button')
    browser.command('wait', '--fn', "!document.getElementById('correctionDetail').hidden")
    browser.command('click', '#correctionEdit')
    browser.command('wait', '--fn', "!document.getElementById('editorSection').classList.contains('hidden')")
    browser.command('click', '#contentTabBtn-manual')
    original = browser.evaluate("document.getElementById('editContent').value")
    browser.command('fill', '#editContent', original + '（单位：米每秒。）')
    browser.command('click', '#saveQuestionBtn')
    browser.command('wait', '--fn', "!isEditorModified() && !isQuestionSaveInFlight()")
    browser.command('click', '#editorSection .question-editor-close')
    browser.command('wait', '--fn', "document.getElementById('editorSection').classList.contains('hidden')")
    browser.command('click', '#correctionReload')
    browser.command('wait', '--fn', "document.getElementById('correctionMeta').textContent.includes('报错后修改')")
    browser.command('select', '#correctionOutcome', 'resolved')
    browser.command('fill', '#correctionResolution', '补充题干单位并对照原答案核对。')
    browser.command('click', '#correctionSave')
    browser.command('wait', '--fn', "document.getElementById('correctionsStatus').textContent.includes('已保存')")
    assert browser.evaluate("fetch('/api/question-issues?status=resolved').then(r=>r.json()).then(x=>x.total)") == 1
    browser.command('click', '#appNavLearning')
    browser.command('wait', '--fn', f"document.getElementById('learnerSelect').value === '{owner}' && document.getElementById('learningStats').textContent.includes('1')")
    assert browser.evaluate('window.LearningIdentity.get()') == owner
    browser.command('set', 'viewport', '375', '812')
    browser.evaluate("selectWorkspace('practice','智能刷题'); true")
    browser.settle()
    assert browser.evaluate('document.documentElement.scrollWidth <= innerWidth')
    browser.command('screenshot', '/tmp/starhope-practice-mobile.png')
    browser.evaluate("selectWorkspace('corrections','题目纠错'); true")
    browser.settle()
    assert browser.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert browser.evaluate("""(() => {
        const box=document.getElementById('appNavCorrections').getBoundingClientRect();
        const boxes=[...document.querySelectorAll('#appNavPrimary > button')].map(el=>el.getBoundingClientRect());
        return box.width >= 44 && box.width < 100 && box.height >= 44 && box.left >= 0 && box.right <= innerWidth &&
            boxes.every(rect=>Math.abs(rect.top-box.top)<1 && rect.width>=44);
    })()""")
    browser.command('screenshot', '/tmp/starhope-corrections-mobile.png')
