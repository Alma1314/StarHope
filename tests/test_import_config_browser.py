"""Import configuration gate against the real page with synthetic sources only."""
import os

import pytest

from test_preview_browser import browser  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get('STARHOPE_TEST_BROWSER') != '1', reason='opt-in isolated browser')


@pytest.mark.parametrize('width,height', [(1440, 1000), (375, 812)])
def test_unified_import_choices_gate_requests_and_selected_cards(browser, tmp_path, width, height):
    browser.command('set', 'viewport', str(width), str(height))
    browser.evaluate(r"""
    (()=>{
        selectWorkspace('import','导入中心');clearAllImportInputs();resetImportState(false);
        window.__configWidth=innerWidth;window.__configRequests=[];
        window.__configFetch=window.fetch;
        window.fetch=(input,options={})=>{
            const url=String(input?.url||input);
            if(url.includes('/api/ai/')||url.includes('/api/upload/')) {
                window.__configRequests.push({url,body:options.body});
                if(url==='/api/ai/parse-paper')return new Promise(resolve=>{window.__finishConfigParse=resolve;});
                if(url==='/api/upload/pdf-task')return Promise.resolve(new Response(JSON.stringify({detail:'合成上传失败，无实际识图'}),{status:400}));
                throw Error('No real uploads or models in this regression');
            }
            return window.__configFetch(input,options);
        };
        return true;
    })()
    """)
    try:
        assert browser.evaluate("document.getElementById('runParseBtn').disabled")
        browser.evaluate("runAIPaperParse();true")
        assert browser.evaluate('window.__configRequests.length') == 0
        browser.command('click', '#importSourceDetails summary')
        browser.command('fill', '#importPaperTitle', '导入配置合成回归')
        browser.command('fill', '#importLatexContent', '求 $1+1$ 的值。')
        assert browser.evaluate("document.getElementById('runParseBtn').disabled")
        browser.command('select', '#importEducationStage', '高中')
        assert browser.evaluate("document.getElementById('runParseBtn').disabled")
        answer_policy = 'preserve' if width == 1440 else 'generate'
        browser.command('select', '#importGenerateAnswers', answer_policy)
        assert not browser.evaluate("document.getElementById('runParseBtn').disabled")
        assert browser.evaluate("document.querySelectorAll('#importInputPane select[id*=EducationStage]').length") == 1
        assert browser.evaluate("document.querySelectorAll('#importInputPane input[type=checkbox]').length") == 1
        browser.command('scrollintoview', '#runParseBtn')
        browser.command('click', '#runParseBtn')
        browser.command('wait', '--fn', 'window.__configRequests.length===1')
        assert browser.evaluate("document.getElementById('importConfiguration').disabled && document.getElementById('runParseBtn').disabled")
        browser.evaluate('runAIPaperParse();true')
        assert browser.evaluate('window.__configRequests.length') == 1
        assert browser.evaluate("window.__configRequests[0].body.get('generate_answers')") == ('false' if answer_policy == 'preserve' else 'true')
        browser.evaluate(r"""
        window.__finishConfigParse(new Response(JSON.stringify({status:'success',questions:[{
            content:window.__configWidth===375?'合成细胞结构题：描述线粒体在呼吸作用中的功能。':'合成力学题：质量为八千克的物体受到十六牛顿合力，求加速度。',answer_markdown:'2',question_type:'detailed_answer',difficulty:'normal',
            subject:'物理',subject_topics:'合成回归',category_compulsory:'',category_chapter:'',category_knowledge:''
        }]}),{status:200,headers:{'Content-Type':'application/json'}}));true
        """)
        browser.command('wait', '--fn', "parsedQuestionsData.length===1&&!window.StarHopeImportConfig.busy")
        assert browser.evaluate("parsedQuestionsData[0].education_stage") == '高中'
        assert not browser.evaluate("document.getElementById('saveAllParsedBtn').disabled")
        # A selected incomplete card blocks every route before any write.
        browser.evaluate(r"""
        (()=>{const input=document.querySelector('#parsed-card-0 .card-qtype');input.value='';input.dispatchEvent(new Event('change',{bubbles:true}));return true;})()
        """)
        assert browser.evaluate("document.getElementById('saveAllParsedBtn').disabled && document.querySelector('#parsed-card-0 .card-save-btn').disabled")
        assert not browser.evaluate('saveAllParsedQuestions()')
        assert not browser.evaluate('saveParsedQuestion(0)')
        assert browser.evaluate("document.querySelector('#parsed-card-0 .card-save-btn').disabled")
        assert not browser.evaluate('parsedQuestionsData[0].saved===true')
        browser.command('select', '#parsed-card-0 .card-qtype', 'detailed_answer')
        assert not browser.evaluate("document.getElementById('saveAllParsedBtn').disabled")
        # Only the now-complete synthetic question is written to the disposable DB.
        assert browser.evaluate('saveAllParsedQuestions()')
        assert browser.evaluate('parsedQuestionsData[0].saved===true')
        # File switches share the stage and verification choice, and PDF requires its type.
        pdf = tmp_path / '合成配置.pdf'
        pdf.write_bytes(b'%PDF-1.4\n%%EOF')
        browser.command('upload', '#texFileInput', str(pdf))
        assert browser.evaluate("document.getElementById('runParseBtn').disabled")
        assert not browser.evaluate("document.getElementById('importAdvancedOptions').open")
        browser.command('select', '#pdfDocumentKind', 'book')
        assert browser.evaluate("document.getElementById('runParseBtn').disabled")
        assert not browser.evaluate("document.getElementById('importAnswerOption').checkVisibility()")
        browser.command('select', '#bookSubject', '物理')
        assert not browser.evaluate("document.getElementById('runParseBtn').disabled")
        assert browser.evaluate("document.getElementById('importEducationStage').value") == '高中'
        browser.evaluate('runAIPaperParse();true')
        browser.command('wait', '--fn', '!window.StarHopeImportConfig.busy')
        assert browser.evaluate("window.__configRequests.at(-1).body.get('book_education_stage')") == '高中'
        assert browser.evaluate("window.__configRequests.at(-1).body.get('generate_answers')") == 'false'
        assert not browser.evaluate("document.getElementById('runParseBtn').disabled")
        browser.command('fill', '#pdfPageRange', '8-2')
        assert browser.evaluate("document.getElementById('runParseBtn').disabled")
        browser.command('fill', '#pdfPageRange', '1-6, 8')
        assert not browser.evaluate("document.getElementById('runParseBtn').disabled")
        browser.command('click', '#importAdvancedOptions summary')
        browser.command('select', '#pdfParseProvider', 'DEEPSEEK')
        assert browser.evaluate("document.getElementById('runParseBtn').disabled")
        browser.command('fill', '#pdfParseModel', 'synthetic-model')
        assert not browser.evaluate("document.getElementById('runParseBtn').disabled")
        browser.command('select', '#pdfOcrEngine', 'mineru')
        assert not browser.evaluate("document.getElementById('pdfMineruFigures').checkVisibility()")
        browser.command('select', '#pdfDocumentKind', 'paper')
        assert browser.evaluate("document.getElementById('importGenerateAnswers').value") == answer_policy
        browser.command('screenshot', str(tmp_path / f'import-config-{width}.png'))
        assert browser.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
        browser.command('uncheck', '#pdfVerifySuspicions')
        word = tmp_path / '合成配置.docx'
        word.write_bytes(b'not sent to the server')
        browser.command('upload', '#texFileInput', str(word))
        assert browser.evaluate("document.getElementById('importVerificationOption').checkVisibility() && !document.getElementById('pdfVerifySuspicions').checked")
        assert not browser.evaluate("document.getElementById('pdfPageRangeContainer').checkVisibility()")
        assert not browser.evaluate("document.getElementById('runParseBtn').disabled")
        browser.evaluate('clearAllImportInputs();true')
        assert browser.evaluate("document.getElementById('runParseBtn').disabled && !document.getElementById('importEducationStage').value")
        assert browser.evaluate("document.getElementById('pdfVerifySuspicions').checked && !document.getElementById('pdfParseProvider').value && !document.getElementById('pdfParseModel').value")
    finally:
        browser.evaluate('window.fetch=window.__configFetch;clearAllImportInputs();resetImportState(false);true')
