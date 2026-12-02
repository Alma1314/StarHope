/* Practice and corrections share the existing learning identity and editor. */
(() => {
    'use strict';
    const $ = id => document.getElementById(id);
    const kinds = {content: '题干或选项', answer: '答案或解析', image: '配图', metadata: '分类标注', other: '其他'};
    const states = {open: '待处理', resolved: '已修正', dismissed: '核对无误／不处理'};
    function node(tag, text, host, cls = '') {
        const el = document.createElement(tag); el.textContent = text; el.className = cls;
        host?.append(el); return el;
    }
    function preview(host, value) {
        host.replaceChildren();
        if (window.renderQuestionPreviewContent) window.renderQuestionPreviewContent(host, value || '暂无内容');
        else host.textContent = value || '暂无内容';
    }
    async function request(path, method = 'GET', payload, timeoutMs = window.StarHopeTimeouts?.QUERY_MS || 60000) {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), timeoutMs);
        try {
            const response = await fetch('/api/' + path, {method, signal: controller.signal,
                ...(payload === undefined ? {} : {headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)})});
            const result = await response.json();
            if (!response.ok) {
                const error = new Error(typeof result.detail === 'string' ? result.detail : '请求未完成，请检查输入后重试');
                error.status = response.status; throw error;
            }
            return result;
        } catch (error) {
            if (error.name === 'AbortError') throw new Error('本地请求超时。再次提交将使用原请求标识，请勿新建重复记录。');
            throw error;
        } finally { clearTimeout(timer); }
    }
    function action(status, handler) {
        return event => {
            // Form cancellation must happen before the first asynchronous step.
            event?.preventDefault();
            Promise.resolve().then(() => handler(event)).catch(error => { $(status).textContent = error.message; });
        };
    }
    const practice = {owner: 0, epoch: 0, loading: 0, profileRead: 0, planRead: 0, question: null,
        attempt: null, pending: null, requestId: '', started: 0, plan: [], recommendations: [], busy: false, timer: null,
        answerPhoto: null, answerPhotoUrl: ''};
    function setAnswerPhoto(file) {
        if (practice.answerPhotoUrl) URL.revokeObjectURL(practice.answerPhotoUrl);
        practice.answerPhoto = file || null;
        practice.answerPhotoUrl = file ? URL.createObjectURL(file) : '';
        $('practiceAnswerPhotoName').textContent = file ? `已选择：${file.name || '手机照片'}（提交时由 AI 转录判分，不保存照片）` : '';
        $('practiceAnswerPhotoClear').hidden = !file;
        if ($('practiceAnswerPhoto').value) $('practiceAnswerPhoto').value = '';
    }
    function dirty() {
        return Boolean(practice.question && !practice.attempt && ($('practiceAnswer').value.trim() || $('practiceChoices').querySelector('input:checked') || practice.answerPhoto || practice.pending));
    }
    function mayReplace() { return !practice.busy && (!dirty() || confirm('当前作答尚未提交，确定放弃并切换？')); }
    function showStage(stage) {
        $('practiceIdle').hidden = stage !== 'idle';
        $('practiceAnswerStage').hidden = stage !== 'answer';
        $('practiceReviewStage').hidden = stage !== 'review';
    }
    function backToIdle() {
        if (practice.busy) return;
        if (practice.attempt || !dirty() || confirm('当前作答尚未提交，确定返回题单？')) reset();
    }
    function reset() {
        practice.loading++; practice.question = null; practice.attempt = null; practice.pending = null;
        $('practiceForm').hidden = true; $('practiceReview').hidden = true; $('practiceReport').hidden = true;
        $('practiceQuestionTitle').textContent = '准备好，开始下一道题';
        $('practiceQuestionBody').textContent = '';
        $('practiceAnswer').value = ''; $('practiceReason').textContent = ''; $('practiceChoices').replaceChildren();
        $('practiceAnswer').readOnly = false; setAnswerPhoto(null); showStage('idle');
    }
    function scope() { return {education_stage: $('practiceStage').value, subject: $('practiceSubject').value}; }
    async function locked(handler) {
        if (practice.busy) return;
        practice.busy = true;
        const controls = [...$('practiceWorkspaceSection').querySelectorAll('input,select,textarea,button')];
        const old = controls.map(el => el.disabled); controls.forEach(el => { el.disabled = true; });
        try { return await handler(); }
        finally { practice.busy = false; controls.forEach((el, i) => { el.disabled = old[i]; }); }
    }
    async function loadProfile() {
        const owner = practice.owner, epoch = practice.epoch, read = ++practice.profileRead;
        if (!owner) return;
        const data = await request('learning/learners/' + owner);
        if (epoch !== practice.epoch || read !== practice.profileRead) return;
        $('practiceIdentity').textContent = data.name + ' · 与学习档案同步';
        const host = $('practiceProfile'); host.replaceChildren();
        node('strong', `已练 ${data.attempts} 次 · 已核对 ${data.graded} 次`, host);
        const metrics = window.LearningWorkspace.computeAbility(data);
        metrics.slice(0, 4).forEach(metric => {
            const row = node('div', '', host, 'practice-metric');
            node('span', metric.label, row); node('strong', metric.value + '%', row);
            const bar = node('progress', '', row); bar.max = 100; bar.value = metric.value;
            bar.setAttribute('aria-label', metric.label); node('small', metric.detail, row);
        });
        node('h4', '下一步练习方向', host);
        (data.practice_focus || []).forEach(item => node('p', `${item.topic} · ${item.action}`, host));
        if (!data.practice_focus?.length) node('p', '继续练习不同题目，积累可核对的知识点证据。', host);
        if (data.ai_profile?.report) node('p', data.ai_profile.report.summary, host, 'practice-pre');
        const updating = ['queued', 'processing'].includes(data.profile_update_state);
        $('practiceProfileStatus').textContent = updating ? '学习统计已更新，AI 正在后台更新这份画像。' :
            data.profile_error || (data.profile_stale ? 'AI 总结尚未跟上最新记录，当前统计已更新。' :
                data.auto_profile ? '画像依据实际核对记录更新；少于3道不同题时证据不足。' : '自动 AI 总结已关闭；学习统计仍即时更新。');
        clearTimeout(practice.timer);
        if (updating && document.body.dataset.workspace === 'practice') {
            practice.timer = setTimeout(() => loadProfile().catch(error => { $('practiceProfileStatus').textContent = error.message; }), 2000);
        }
    }
    async function loadPlan() {
        const epoch = practice.epoch, read = ++practice.planRead;
        if (!practice.owner) return;
        const filters = scope(), owner = practice.owner;
        const [daily, recommended] = await Promise.all([
            request(`learning/learners/${owner}/daily-practice`, 'POST', filters),
            request(`learning/learners/${owner}/recommendations?` + new URLSearchParams({...filters, limit: '10'}))
        ]);
        if (epoch !== practice.epoch || read !== practice.planRead) return;
        practice.plan = daily.items; practice.recommendations = recommended.items;
        $('practiceProgress').textContent = `今日已作答 ${daily.completed}/${daily.total} · 已核对 ${daily.graded}`;
        $('practiceProgressBar').max = Math.max(1, daily.total); $('practiceProgressBar').value = daily.completed;
        const host = $('practiceRecommendations'); host.replaceChildren();
        const seen = new Set();
        const items = [...daily.items, ...recommended.items];
        items.forEach(row => {
            if (seen.has(row.id)) return; seen.add(row.id);
            const button = node('button', '', host, 'practice-recommendation'); button.type = 'button';
            node('strong', `#${row.id} · ${row.completed ? '已作答' : row.available === false ? '暂不可用' : '推荐练习'}`, button);
            preview(node('div', '', button, 'learning-preview'), row.content_excerpt);
            node('small', row.reason, button);
            if (row.available === false && row.completed) node('small', '可点击查看原题并提交纠错；本次作答已保存。', button);
            if (row.available === false && !row.completed) button.disabled = true;
            button.addEventListener('click', action('practiceStatus', () => choose(row)));
        });
        if (!seen.size) node('p', '当前范围暂无可推荐题目。可调整学段、学科，或先补充题库。', host);
    }
    async function openPractice() {
        const epoch = ++practice.epoch;
        const profiles = await request('learning/learners');
        const preferred = window.LearningIdentity.get();
        let owner = profiles.items.find(row => row.id === preferred) || profiles.items[0];
        if (!owner) owner = await request('learning/default-learner', 'POST');
        if (epoch !== practice.epoch) return;
        if (practice.owner && owner.id !== practice.owner) {
            if (!mayReplace()) { window.selectWorkspace('learning', '学习档案'); return; }
            reset();
        }
        practice.owner = owner.id; window.LearningIdentity.set(owner.id);
        $('practiceStatus').textContent = '先作答提交，AI 会自动判分并更新同一份学习画像。';
        await Promise.all([loadProfile(), loadPlan()]);
    }
    async function choose(row) {
        if (!mayReplace()) return;
        const epoch = practice.epoch, read = ++practice.loading;
        const data = await request('learning/practice/' + row.id);
        if (epoch !== practice.epoch || read !== practice.loading) return;
        reset(); practice.question = data; practice.requestId = crypto.randomUUID(); practice.started = performance.now();
        $('practiceQuestionTitle').textContent = '#' + row.id + ' · ' + data.subject;
        $('practiceReason').textContent = row.reason || '自主练习';
        preview($('practiceQuestionBody'), data.content);
        $('practiceReport').hidden = false; $('practiceForm').hidden = false;
        const choices = $('practiceChoices');
        choices.hidden = !['single_choice', 'multi_choice'].includes(data.question_type);
        if (!choices.hidden) {
            node('legend', data.question_type === 'multi_choice' ? '选择答案（多选）' : '选择答案（单选）', choices);
            const labels = [...$('practiceQuestionBody').querySelectorAll('.choices-label')].map(el => el.textContent.trim().replace(/[.．、]$/, ''));
            const values = labels.length >= 2 && labels.length <= 8 && labels.every((value, index) => value === 'ABCDEFGH'[index]) ? labels : ['A', 'B', 'C', 'D'];
            values.forEach(value => {
                const label = node('label', '', choices);
                const input = document.createElement('input'); input.type = data.question_type === 'multi_choice' ? 'checkbox' : 'radio';
                input.name = 'practice-choice'; input.value = value; label.append(input); node('span', value, label);
            });
        }
        showStage('answer');
        $('practiceQuestionTitle').focus({preventScroll: true});
        $('practiceQuestionBody').scrollIntoView({block: 'nearest', behavior: 'smooth'});
    }
    async function next() {
        const completed = new Set(practice.plan.filter(row => row.completed).map(row => row.id));
        const row = [...practice.plan, ...practice.recommendations].find(row => row.available !== false && !completed.has(row.id) && row.id !== practice.question?.question_id);
        if (row) await choose(row);
        else $('practiceStatus').textContent = '当前推荐已完成或暂无其他可用题目。可刷新推荐或调整练习范围。';
    }
    async function submit() {
        if (!practice.question || practice.attempt) return;
        const selected = [...$('practiceChoices').querySelectorAll('input:checked')].map(el => el.value);
        if (!practice.pending && !$('practiceChoices').hidden && !selected.length) throw new Error('请先选择答案。');
        const answer = [selected.join('、'), $('practiceAnswer').value.trim()].filter(Boolean).join('\n');
        if (!practice.pending && !answer && !practice.answerPhoto) throw new Error('请先填写作答、选择答案或拍照上传解答。');
        await locked(async () => {
            let answerImage = '';
            if (!practice.pending && practice.answerPhoto) {
                answerImage = await new Promise((resolve, reject) => {
                    const reader = new FileReader();
                    reader.onload = () => resolve(String(reader.result || ''));
                    reader.onerror = () => reject(new Error('读取解答照片失败，请重试。'));
                    reader.readAsDataURL(practice.answerPhoto);
                });
            }
            practice.pending ||= {request_id: practice.requestId, question_id: practice.question.question_id,
                question_revision: practice.question.question_revision, student_answer: answer, origin: 'practice', outcome: 'ungraded',
                answer_image: answerImage || undefined,
                elapsed_seconds: Math.min(86400, Math.max(0, Math.round((performance.now() - practice.started) / 1000)))};
            $('practiceStatus').textContent = '正在提交，AI 正在自动批改…';
            let row;
            try { row = await request(`learning/learners/${practice.owner}/attempts`, 'POST', practice.pending,
                window.StarHopeTimeouts?.UPLOAD_MS || 600000); }
            catch (error) {
                if ([400, 404, 409, 422].includes(error.status)) practice.pending = null;
                else {
                    $('practiceAnswer').readOnly = true;
                    error.message += ' 已保留原作答，再次点击提交会原样确认上次请求。';
                }
                throw error;
            }
            practice.pending = null; practice.attempt = row; setAnswerPhoto(null);
            $('practiceForm').hidden = true; $('practiceReview').hidden = false;
            $('practiceReviewTitle').textContent = `#${row.question_id} · ${row.subject}`;
            preview($('practiceReviewQuestion'), row.content || '');
            showStage('review');
            $('practiceSubmitted').textContent = row.student_answer;
            preview($('practiceReference'), row.reference_answer || '原题暂无参考答案，未自动判分。');
            $('practiceOutcome').value = row.outcome; $('practiceNotes').value = row.notes || '';
            $('practiceErrors').querySelectorAll('input').forEach(input => { input.checked = (row.error_types || []).includes(input.value); });
            const assessment = row.assessment || {};
            const notes = [];
            if (assessment.reason) notes.push('AI 分析：' + assessment.reason);
            if (assessment.suggestion) notes.push('建议：' + assessment.suggestion);
            if (assessment.image_note) notes.push(assessment.image_note);
            if (assessment.grading_error) notes.push(assessment.grading_error);
            if (row.bank_answer_filled) notes.push('本题原无答案，AI 参考解答已写入题库，请核对。');
            $('practiceAiNote').textContent = notes.join(' '); $('practiceAiNote').hidden = !notes.length;
            const autoGraded = row.assessment_source === 'practice_ai' && !assessment.grading_error && row.outcome !== 'ungraded';
            $('practiceStatus').textContent = autoGraded ? '作答已保存，AI 已自动判分；如需修正可修改结果后保存。'
                : '作答已保存，AI 未能自动判分；可对照原答案人工核对。';
        });
        await Promise.all([loadProfile(), loadPlan()]);
    }
    async function grade() {
        if (!practice.attempt) return;
        await locked(async () => {
            const row = practice.attempt;
            practice.attempt = await request(`learning/learners/${practice.owner}/attempts/${row.id}`, 'PATCH', {
                revision: row.revision, outcome: $('practiceOutcome').value, notes: $('practiceNotes').value,
                error_types: [...$('practiceErrors').querySelectorAll('input:checked')].map(el => el.value)
            });
            $('practiceStatus').textContent = '核对已保存，学习统计、推荐和同一份用户画像正在同步。';
        });
        await Promise.all([loadProfile(), loadPlan()]);
    }
    let reportContext = null, reportPending = null, reporting = false, reportRevision = null;
    function openReport() {
        if (!practice.question) return;
        if (!reportPending) {
            reportContext = {request_id: crypto.randomUUID(), question_id: practice.question.question_id,
                learner_id: practice.owner, question_revision: practice.question.question_revision};
            // The bank answer can be filled by the AI moments ago; report
            // against the current revision instead of failing with 409.
            reportRevision = request('learning/practice/' + reportContext.question_id)
                .then(fresh => fresh && fresh.question_revision || null).catch(() => null);
            $('questionReportDescription').value = ''; $('questionReportStatus').textContent = '';
        }
        $('questionReportTitle').textContent = `标注题目问题 · #${(reportPending || reportContext).question_id}`;
        $('questionReportKind').disabled = Boolean(reportPending);
        $('questionReportDescription').readOnly = Boolean(reportPending);
        $('questionReportDialog').showModal();
    }
    async function report() {
        if (reporting || !reportContext) return;
        if (!reportPending) {
            const description = $('questionReportDescription').value.trim();
            if (!description) { reportPending = null; throw new Error('请填写具体问题。'); }
            const revision = (reportRevision && await reportRevision) || reportContext.question_revision;
            reportPending = {...reportContext, question_revision: revision,
                kind: $('questionReportKind').value, description};
        }
        reporting = true; $('questionReportSubmit').disabled = true;
        try {
            await request('question-issues', 'POST', reportPending);
            reportPending = null; reportRevision = null; $('questionReportDialog').close();
            $('practiceStatus').textContent = '报错已保存，可在“题目纠错”处理。该题暂不进入推荐，不影响个人核对记录。';
        } catch (error) {
            if ([400, 404, 409, 422].includes(error.status)) { reportPending = null; reportRevision = null; }
            else {
                $('questionReportKind').disabled = true; $('questionReportDescription').readOnly = true;
                error.message += ' 已保留原报错，再次提交会原样确认上次请求。';
            }
            $('practiceStatus').textContent = '题目报错未提交：' + error.message;
            throw error;
        } finally { reporting = false; $('questionReportSubmit').disabled = false; }
        await loadPlan().catch(error => { $('practiceStatus').textContent = '报错已保存，推荐刷新未完成：' + error.message; });
    }
    const corrections = {page: 1, serial: 0, read: 0, selected: null, busy: false};
    async function listIssues() {
        const token = ++corrections.serial;
        const data = await request('question-issues?' + new URLSearchParams({status: $('correctionsFilter').value, page: String(corrections.page)}));
        if (token !== corrections.serial) return;
        const host = $('correctionsList'); host.replaceChildren();
        data.items.forEach(row => {
            const button = node('button', '', host, 'practice-recommendation'); button.type = 'button';
            node('strong', `${row.question_id ? '#' + row.question_id : '原题已删除'} · ${kinds[row.kind]} · ${states[row.status]}`, button);
            node('p', row.description, button); preview(node('div', '', button, 'learning-preview'), row.content_excerpt);
            button.addEventListener('click', action('correctionsStatus', () => selectIssue(row.id)));
        });
        if (!data.items.length) node('p', '这个状态下没有报错记录。', host);
        $('correctionsPage').textContent = `${data.page}/${data.total_pages} · 共${data.total}条`;
        $('correctionsPrev').disabled = data.page <= 1; $('correctionsNext').disabled = data.page >= data.total_pages;
    }
    function correctionDirty() {
        return corrections.selected && ($('correctionResolution').value !== corrections.selected.resolution ||
            $('correctionOutcome').value !== corrections.selected.status);
    }
    async function selectIssue(id, preserve = false) {
        if (corrections.busy || (!preserve && correctionDirty() && !confirm('处理说明尚未保存，确定切换？'))) return;
        const token = ++corrections.read, data = await request('question-issues/' + id);
        if (token !== corrections.read) return;
        corrections.selected = data;
        $('correctionEmpty').hidden = true; $('correctionDetail').hidden = false;
        $('correctionHeading').textContent = `${data.question_id ? '#' + data.question_id : '原题已删除'} · ${kinds[data.kind]} · ${states[data.status]}`;
        $('correctionDescription').textContent = data.description;
        $('correctionMeta').textContent = data.question?.changed_since_report ? '题目已在报错后修改，请对照问题核对。' : '先编辑并保存原题，再重新核对；无需修改时可选择“核对无误／不处理”。';
        preview($('correctionQuestion'), data.question?.content || '原题已删除，报错说明仍保留。');
        preview($('correctionAnswer'), data.question?.answer_markdown);
        $('correctionEdit').disabled = !data.question;
        if (!preserve) { $('correctionOutcome').value = data.status; $('correctionResolution').value = data.resolution; }
    }
    async function resolveIssue() {
        if (!corrections.selected || corrections.busy) return;
        corrections.busy = true; $('correctionSave').disabled = true;
        try {
            const row = corrections.selected;
            await request('question-issues/' + row.id, 'PATCH', {revision: row.revision,
                current_question_revision: row.question?.question_revision || '', status: $('correctionOutcome').value,
                resolution: $('correctionResolution').value.trim()});
            // Commit succeeded; keep its status even if the subsequent list refresh fails.
            corrections.selected = null; $('correctionDetail').hidden = true; $('correctionEmpty').hidden = false;
            $('correctionsStatus').textContent = '处理结果已保存。';
            await listIssues();
        } finally { corrections.busy = false; $('correctionSave').disabled = false; }
    }
    function receivePhoto(file) {
        if (!practice.question) { $('practiceStatus').textContent = '请先在智能刷题中选择一道题，再从手机照片选择作答。'; return false; }
        if (practice.attempt) { $('practiceStatus').textContent = '本题已提交，请选择下一题后再使用手机照片作答。'; return false; }
        setAnswerPhoto(file);
        $('practiceStatus').textContent = '已接收手机照片，提交时由 AI 转录并判分。';
        return true;
    }
    window.PracticeWorkspace = {open: () => openPractice().catch(error => { $('practiceStatus').textContent = error.message; }), receivePhoto};
    window.QuestionCorrections = {open: () => listIssues().catch(error => { $('correctionsStatus').textContent = error.message; })};
    document.addEventListener('DOMContentLoaded', () => {
        $('practiceForm').addEventListener('submit', action('practiceStatus', submit));
        $('practiceAnswerPhoto').addEventListener('change', () => {
            const file = $('practiceAnswerPhoto').files[0];
            if (file) setAnswerPhoto(file);
        });
        $('practiceAnswerPhotoClear').addEventListener('click', () => setAnswerPhoto(null));
        $('practiceGrade').addEventListener('click', action('practiceStatus', grade));
        $('practiceNext').addEventListener('click', action('practiceStatus', next));
        $('practiceStart').addEventListener('click', action('practiceStatus', next));
        $('practiceRefresh').addEventListener('click', action('practiceStatus', () => Promise.all([loadPlan(), loadProfile()])));
        let previousScope = scope();
        ['practiceStage', 'practiceSubject'].forEach(id => $(id).addEventListener('change', action('practiceStatus', async () => {
            if (!mayReplace()) { $('practiceStage').value = previousScope.education_stage; $('practiceSubject').value = previousScope.subject; return; }
            previousScope = scope(); practice.epoch++; reset(); await loadPlan();
        })));
        Object.entries({concept: '概念', condition: '条件', method: '方法', calculation: '计算', expression: '表达', omission: '遗漏', unknown: '待确认'}).forEach(([key, label]) => {
            const option = node('label', '', $('practiceErrors'));
            const input = document.createElement('input'); input.type = 'checkbox'; input.value = key;
            option.append(input); node('span', label, option);
        });
        $('practiceReport').addEventListener('click', openReport);
        $('practiceReviewReport').addEventListener('click', openReport);
        $('practiceBack').addEventListener('click', action('practiceStatus', backToIdle));
        $('practiceReviewBack').addEventListener('click', action('practiceStatus', backToIdle));
        $('questionReportForm').addEventListener('submit', action('questionReportStatus', report));
        $('questionReportCancel').addEventListener('click', () => { if (!reporting) $('questionReportDialog').close(); });
        $('questionReportDialog').addEventListener('cancel', event => { if (reporting) event.preventDefault(); });
        $('correctionsFilter').addEventListener('change', action('correctionsStatus', () => { corrections.page = 1; return listIssues(); }));
        $('correctionsPrev').addEventListener('click', action('correctionsStatus', () => { corrections.page--; return listIssues(); }));
        $('correctionsNext').addEventListener('click', action('correctionsStatus', () => { corrections.page++; return listIssues(); }));
        $('correctionsRefresh').addEventListener('click', action('correctionsStatus', () => Promise.all([listIssues(), corrections.selected ? selectIssue(corrections.selected.id, true) : null])));
        $('correctionReload').addEventListener('click', action('correctionsStatus', () => corrections.selected && selectIssue(corrections.selected.id, true)));
        $('correctionForm').addEventListener('submit', action('correctionsStatus', resolveIssue));
        $('correctionEdit').addEventListener('click', action('correctionsStatus', () => {
            const qid = corrections.selected?.question_id;
            if (!qid) return;
            checkAndSwitch(async () => {
                const loaded = await selectQuestion({id: qid}, {silent: true});
                if (loaded && corrections.selected?.question_id === qid && document.body.dataset.workspace === 'corrections') window.openQuestionEditorModal();
            });
        }));
        window.addEventListener('beforeunload', event => {
            if (dirty() || correctionDirty() || reportPending) { event.preventDefault(); event.returnValue = ''; }
        });
    }, {once: true});
})();
