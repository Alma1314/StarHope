/* Book-specific controls share the existing import cards and save pipeline. */
function syncBookImportOptions() {
    const book = Boolean(window.currentPdfFile) && document.getElementById('pdfDocumentKind')?.value === 'book';
    ['bookSubjectOption', 'bookImportHint'].forEach(id => { const el = document.getElementById(id); if (el) el.hidden = !book; });
    const generate = document.getElementById('importGenerateAnswers');
    if (generate) generate.disabled = book;
    const answerOption = document.getElementById('importAnswerOption');
    if (answerOption) answerOption.hidden = book;
    window.StarHopeImportConfig?.refresh();
}

// One shared configuration gate for file selection, pasted text and task retries.
window.StarHopeImportConfig = (() => {
    const el = id => document.getElementById(id);
    let busy = false;
    function missing() {
        const problems = [];
        if (window.currentTexReadToken) problems.push(['texDropzone', '等待文件读取完成']);
        if (!window.currentPdfFile && !window.currentDocxFile && !el('importLatexContent')?.value.trim()) {
            problems.push(['texDropzone', '上传文件或粘贴题目内容']);
        }
        if (!el('importEducationStage')?.value) problems.push(['importEducationStage', '选择教育学段']);
        const pdf = Boolean(window.currentPdfFile);
        const book = pdf && el('pdfDocumentKind')?.value === 'book';
        if (pdf && !['paper', 'book'].includes(el('pdfDocumentKind')?.value)) problems.push(['pdfDocumentKind', '选择 PDF 内容类型']);
        if (book && !el('bookSubject')?.value) problems.push(['bookSubject', '选择书籍学科']);
        if (!book && !['preserve', 'generate'].includes(el('importGenerateAnswers')?.value)) problems.push(['importGenerateAnswers', '选择缺失答案处理方式']);
        if (pdf && el('pdfPageRange')?.value.trim()) {
            const range = el('pdfPageRange').value.trim();
            const valid = range.split(',').every(part => {
                const match = /^\s*([1-9]\d*)(?:\s*-\s*([1-9]\d*))?\s*$/.exec(part);
                return match && Number.isSafeInteger(Number(match[1])) && (!match[2]
                    || (Number.isSafeInteger(Number(match[2])) && Number(match[2]) >= Number(match[1])));
            });
            if (!valid) problems.push(['pdfPageRange', '填写有效页码范围，如 1-6, 8（或留空处理全部）']);
        }
        if (pdf && el('pdfParseProvider')?.value && !el('pdfParseModel')?.value.trim()) {
            problems.push(['pdfParseModel', '填写所选 API 的拆题模型名']);
        }
        return problems;
    }
    function refresh() {
        const pdf = Boolean(window.currentPdfFile);
        const word = Boolean(window.currentDocxFile);
        if (el('pdfDocumentKind')) el('pdfDocumentKind').disabled = !pdf;
        if (el('bookSubject')) el('bookSubject').disabled = !pdf || el('pdfDocumentKind')?.value !== 'book';
        const verification = el('importVerificationOption');
        const enabled = word || (pdf && selectedPdfStrategy() === 'layout_aware');
        if (verification) verification.hidden = !enabled;
        if (el('pdfVerifySuspicions')) el('pdfVerifySuspicions').disabled = !enabled;
        if (el('pdfVerifySuspicionsNote')) el('pdfVerifySuspicionsNote').textContent = word
            ? '对照 Word 原页核对疑点；明确差异自动修正并复核，最多 3 轮。'
            : enabled ? '对照 PDF 原页核对疑点，保留待核对说明；题文可在本地校对后入库。'
                : '仅智能图文提取模式可用；当前模式不额外调用模型核验疑点。';
        // MinerU OCR already supplies figure locations; show this choice once.
        const figures = el('pdfMineruFigures');
        if (figures) figures.parentElement.hidden = el('pdfOcrEngine')?.value === 'mineru';
        const dpi = el('pdfWholePageOcrDpi');
        if (dpi) dpi.parentElement.hidden = el('pdfOcrEngine')?.value === 'mineru';
        const problems = missing();
        if (el('runParseBtn')) el('runParseBtn').disabled = busy || problems.length > 0;
        if (el('importConfiguration')) el('importConfiguration').disabled = busy;
        const hint = el('importReadinessHint');
        if (hint) {
            hint.textContent = busy ? '正在解析，请等待完成或中止当前任务。'
                : problems.length ? '还需：' + problems.map(([, text]) => text).join('；') + '。'
                    : '必选项已完成，可以开始解析。校对题卡后再入库。';
            hint.classList.toggle('is-complete', !busy && !problems.length);
        }
        ['importEducationStage', 'pdfDocumentKind', 'bookSubject', 'importGenerateAnswers', 'pdfPageRange', 'pdfParseModel'].forEach(id => {
            el(id)?.setAttribute('aria-invalid', String(problems.some(([target]) => target === id)));
        });
        return problems;
    }
    function validate() {
        const problems = refresh();
        if (busy || problems.length) {
            showToast(busy ? '当前解析尚未结束，请等待完成。' : '请先' + problems[0][1] + '。', 'warning');
            const target = el(problems[0]?.[0]);
            const details = target?.closest('details');
            if (details) details.open = true;
            target?.scrollIntoView({block: 'center'});
            target?.focus();
            return false;
        }
        return true;
    }
    document.addEventListener('DOMContentLoaded', () => {
        const pane = el('importInputPane');
        pane?.addEventListener('input', refresh);
        pane?.addEventListener('change', refresh);
        // Includes async programmatic fills and restored document state.
        syncBookImportOptions();
        const cards = el('parsedCardsContainer');
        ['input', 'change'].forEach(event => cards?.addEventListener(event, () => updateSelectedCount()));
    });
    return {refresh, validate, get busy() { return busy; }, setBusy(value) { busy = value; refresh(); }};
})();

function renderBookImportQuestion(host, source, options = {}) {
    host.replaceChildren();
    const text = String(source || '');
    if (typeof window.renderQuestionPreviewContent === 'function') {
        try {
            window.renderQuestionPreviewContent(host, text, options);
            return;
        } catch (_) { /* fall back to plain text below */ }
    }
    host.textContent = text;
}

function renderParsedSubjectFields(card, question, index) {
    const host = document.createElement('div');
    host.className = 'grid grid-cols-1 sm:grid-cols-2 gap-2';
    const label = document.createElement('label');
    label.className = 'text-xs text-slate-600'; label.textContent = '学科';
    const select = document.createElement('select');
    select.className = 'card-subject glass-select w-full px-2 py-2 rounded-lg';
    ['数学', '物理', '化学', '生物', '语文', '英语', '历史', '地理', '政治', '信息技术', '其他'].forEach(value => {
        const option = document.createElement('option'); option.value = value; option.textContent = value; select.append(option);
    });
    select.value = question.subject || '数学'; label.append(select); host.append(label);
    const stageLabel = document.createElement('label'); stageLabel.className = 'text-xs text-slate-600'; stageLabel.textContent = '教育学段';
    const stage = document.createElement('select'); stage.className = 'card-education-stage glass-select w-full px-2 py-2 rounded-lg';
    stage.innerHTML = educationStageOptions(question.education_stage || '未标注'); stageLabel.append(stage); host.append(stageLabel);
    const topicsLabel = document.createElement('label');
    topicsLabel.className = 'text-xs text-slate-600'; topicsLabel.textContent = '知识点（每行一个，可修改 AI 建议）';
    const topics = document.createElement('textarea'); topics.rows = 2; topics.maxLength = 2000;
    topics.className = 'card-subject-topics glass-input w-full px-2 py-2 rounded-lg';
    topics.value = question.subject_topics || ''; topicsLabel.append(topics); host.append(topicsLabel);
    card.insertBefore(host, card.children[1]);
    const syncVisibility = () => {
        const math = parsedUsesMathCurriculum(question);
        [card.querySelector('.card-compulsory')?.parentElement, card.querySelector('.card-knowledge-points'),
            card.querySelector('.card-classification-review')].filter(Boolean).forEach(el => {
                el.hidden = !math; el.style.display = math ? '' : 'none';
            });
    };
    const update = () => {
        question.education_stage = stage.value; question.subject = select.value; question.subject_topics = topics.value;
        syncVisibility();
        updateParsedSavedState(index);
        window.StarHopeDocumentImportSession?.saveSoon();
    };
    stage.addEventListener('change', update); select.addEventListener('change', update); topics.addEventListener('input', update); syncVisibility();
    if (question.book_import) {
        const note = document.createElement('p'); note.className = 'text-xs text-slate-500';
        note.textContent = '书籍题目按原书章节和 PDF 页码记录来源；知识点与难度是待核对的 AI 建议。'; host.after(note);
    }
}

function renderBookImportReport(report) {
    document.getElementById('bookImportReport')?.remove();
    const book = report?.book_import;
    if (!book) return;
    const panel = document.createElement('details'); panel.id = 'bookImportReport'; panel.open = true;
    panel.className = 'glass-panel rounded-xl border border-indigo-200 p-3 space-y-2 text-xs shrink-0';
    const heading = document.createElement('summary'); heading.className = 'font-semibold cursor-pointer';
    heading.textContent = `书籍提取报告：${book.questions || 0} 题，已配对 ${book.matched_answers || 0} 份集中答案，${book.missing_answers || 0} 题暂无答案`;
    panel.append(heading);
    const note = document.createElement('p');
    note.textContent = '仅提取书中原答案，未自动解题。AI 可能漏题或识别有误，请对照原页核对；以下原答案可人工指定题卡。'; panel.append(note);
    (book.unresolved || []).forEach(value => { const row = document.createElement('p'); row.textContent = value; row.className = 'text-amber-800 whitespace-pre-wrap'; panel.append(row); });
    (book.unmatched_answers || []).forEach(answer => {
        const item = document.createElement('details'); item.className = 'border-t pt-2';
        const summary = document.createElement('summary'); summary.className = 'cursor-pointer';
        summary.textContent = ['待配对原答案', answer.chapter, answer.section, answer.number, `PDF第${answer.start_page}–${answer.end_page}页`].filter(Boolean).join(' · '); item.append(summary);
        const text = document.createElement('div'); text.className = 'book-import-answer-preview ui-rendered-question';
        item.addEventListener('toggle', () => renderBookImportQuestion(text, answer.content), { once: true });
        item.append(text);
        const label = document.createElement('label'); label.textContent = '人工指定题卡：';
        const select = document.createElement('select'); select.className = 'glass-select max-w-full px-2 py-2 rounded-lg';
        const placeholder = document.createElement('option'); placeholder.value = ''; placeholder.textContent = '请选择并对照原书确认'; select.append(placeholder);
        parsedQuestionsData.forEach((question, index) => {
            const option = document.createElement('option'); option.value = String(index);
            const type = typeof getTypeText === 'function' ? getTypeText(question.question_type) : (question.question_type || '未标题型');
            const source = String(question.source || '').slice(0, 80);
            option.textContent = `第${index + 1}题 · ${type}${source ? ' · ' + source : ''}`; select.append(option);
        });
        label.append(select); item.append(label);
        const questionPreview = document.createElement('div');
        questionPreview.className = 'book-import-question-preview ui-rendered-question';
        questionPreview.hidden = true;
        item.append(questionPreview);
        select.addEventListener('change', () => {
            const question = select.value === '' ? null : parsedQuestionsData[Number(select.value)];
            if (!question) {
                questionPreview.hidden = true; questionPreview.replaceChildren(); return;
            }
            questionPreview.hidden = false;
            renderBookImportQuestion(questionPreview, question.content || '');
        });
        const button = document.createElement('button'); button.type = 'button'; button.className = 'glass-btn px-3 py-2 rounded-lg'; button.textContent = '确认配对并填入';
        button.addEventListener('click', () => {
            if (select.value === '') return;
            const index = Number(select.value), question = parsedQuestionsData[index];
            const card = document.getElementById(`parsed-card-${index}`), input = card?.querySelector('.card-answer-textarea');
            if (!question || !input || question.saved || input.value.trim()) { showToast('请选一张尚未入库且答案为空的题卡，已有答案可在题卡中人工编辑。', 'warning'); return; }
            input.value = answer.content; input.dispatchEvent(new Event('input', {bubbles: true}));
            const source = card.querySelector('.card-source'); source.value += ` · 原答案PDF第${answer.start_page}–${answer.end_page}页`;
            source.dispatchEvent(new Event('change', {bubbles: true}));
            question.answer_markdown = answer.content; question.source = source.value;
            button.disabled = true; button.textContent = `已填入第${index + 1}题`;
            window.StarHopeDocumentImportSession?.saveSoon();
        }); item.append(button); panel.append(item);
    });
    document.getElementById('parsedQuestionsWrapper')?.prepend(panel);
}
