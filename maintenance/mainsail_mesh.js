/* LUGOWARE: add a bed mesh choice to Mainsail's existing confirmation dialog. */
(() => {
  if (window.lugoMeshChoiceInstalled) return;
  window.lugoMeshChoiceInstalled = true;
  const style = document.createElement('style');
  style.textContent = '[data-lugo-mesh] input{appearance:none!important;width:38px!important;height:22px!important;border-radius:12px;background:#666;position:relative;margin:0;flex-shrink:0}[data-lugo-mesh] input:before{content:"";position:absolute;width:18px;height:18px;top:2px;left:2px;border-radius:50%;background:white}[data-lugo-mesh] input:checked{background:#2196f3}[data-lugo-mesh] input:checked:before{left:18px}[data-lugo-mesh] input:focus-visible{outline:2px solid white;outline-offset:3px}';
  document.head.append(style);
  function findVm(el) {
    let vm = el.__vue__;
    for (let n = 0; vm && n < 15; n++, vm = vm.$parent) {
      if (typeof vm.startPrint === 'function' && vm.file && typeof vm.currentPath === 'string' && vm.$socket) return vm;
    }
    return null;
  }
  // Only one in-flight start across all open dialogs. Never retry an uncertain RPC.
  let pending = false;
  const notices = {
    ko: ['베드 메쉬', '파일 경로를 확인하세요.', '출력 요청 중…', '출력 시작 실패. 연결 상태와 콘솔을 확인하세요.', '출력 응답을 확인할 수 없습니다. 재시도 전에 프린터 상태를 확인하세요.'],
    en: ['Bed mesh', 'Check the file path.', 'Starting print…', 'Print start failed. Check the connection and console.', 'No confirmation. Check printer status before retrying.'],
    ja: ['ベッドメッシュ', 'ファイルのパスを確認してください。', '印刷開始中…', '印刷開始に失敗しました。接続とコンソールを確認してください。', '応答を確認できません。再試行前に印刷状態を確認してください。'],
    zh: ['床网格', '请检查文件路径。', '正在启动打印…', '打印启动失败，请检查连接和控制台。', '未收到确认。重试前请检查打印机状态。'],
    es: ['Malla de cama', 'Comprueba la ruta del archivo.', 'Iniciando impresión…', 'No se pudo iniciar. Revisa la conexión y la consola.', 'Sin confirmación. Comprueba la impresora antes de reintentar.']
  };

  const progress = {
    ko: ['파일 분석 중입니다. 다시 시작하지 마세요.', '파일 분석에 실패했습니다. 콘솔을 확인하세요.', '선택한 파일의 출력이 완료됐습니다.', '이전 요청이 있습니다. 프린터 상태를 먼저 확인하세요.'],
    en: ['Analyzing file. Do not start again.', 'File analysis failed. Check the console.', 'The selected print is complete.', 'Previous request detected. Check printer status first.'],
    ja: ['ファイルを解析中です。再度開始しないでください。', '解析に失敗しました。コンソールを確認してください。', '選択した印刷が完了しました。', '前の要求があります。先にプリンターの状態を確認してください。'],
    zh: ['正在分析文件。请勿重复启动。', '文件分析失败。请检查控制台。', '所选文件已打印完成。', '已有请求。请先检查打印机状态。'],
    es: ['Analizando el archivo. No inicies otra impresión.', 'Error de análisis. Revisa la consola.', 'La impresión seleccionada ha terminado.', 'Hay una solicitud previa. Comprueba el estado de la impresora.']
  };
  function snapshot(vm) {
    const p = vm.$store?.state?.printer;
    const job = p?.print_stats, analysis = p?.lugo_preanalysis;
    return {state:job?.state, file:job?.filename, active:p?.virtual_sdcard?.is_active,
      generation:analysis?.generation, analysis:analysis?.state, name:analysis?.filename};
  }
  const busy = s => ['printing','paused'].includes(s.state) || s.active ||
    ['reading','finishing'].includes(s.analysis);

  // Mainsail already subscribes to printer objects. No extra RPC or retry.
  async function verify(vm, ui, socket, filename, before) {
    const path = selectedPath(vm, filename);
    if (!path || path !== ui.path) return 4;
    for (let tick=0; tick<=65; tick++) {
      if (vm.$socket !== socket || vm.__lugoMeshUI !== ui || !ui.row.isConnected ||
          !ui.dialog.matches('.v-dialog--active') || selectedPath(vm, filename) !== path) return 4;
      const now = snapshot(vm);
      const same = typeof now.file === 'string' &&
        now.file.replace(/^\//, '') === ui.rawPath;
      const fresh = Number.isInteger(before.generation) && now.generation > before.generation &&
        now.name === path.split('/').pop();
      if (fresh && now.analysis === 'error') return 6;
      if (now.state === 'error' && before.state !== 'error') return 3;
      if (now.state === 'printing' && same && now.active === true && before.state) return 0;
      if (same && now.state === 'complete' && before.state && before.state !== 'complete') return 7;
      if (fresh && ['reading','finishing'].includes(now.analysis)) {
        ui.note.textContent = ui.words[5];
        if (tick === 65) return 4;
      } else if (tick >= 40) {
        return 4;
      }
      await new Promise(resolve => setTimeout(resolve, tick < 40 ? 250 : 2000));
    }
    return 4;
  }

  function selectedPath(vm, name) {
    const selected = vm.file?.filename;
    if (name === undefined || name === '') name = selected;
    if (typeof name !== 'string' || !name || name !== selected) return null;
    // Mainsail may supply a root-relative filename from search results.
    const path = (name.includes('/') ? name : vm.currentPath.replace(/\/+$/, '') + '/' + name).replace(/^\//, '');
    if (/[\x00-\x1f\x7f\\;#*]/.test(path) || /^[A-Za-z]:/.test(path) ||
        path.split('/').some(p => !p.trim() || p === '.' || p === '..')) return null;
    return path.replace(/"/g, '\\"');
  }

  function send(socket, params) {
    const method = 'printer.gcode.script';
    if (typeof socket.request === 'function') return socket.request(method, params);
    if (socket.instance && socket.instance.readyState !== 1) throw Error('Socket closed');
    if (typeof socket.emitAndWait === 'function') return socket.emitAndWait(method, params);
    if (typeof socket.emit !== 'function') throw Error('No supported socket API');
    // Older emit returns void. Wait for its RPC response when available.
    const ws = socket.instance;
    const id = socket.messageId;
    if (!Number.isSafeInteger(id) || typeof ws?.addEventListener !== 'function')
      return socket.emit(method, params, {});
    return new Promise((resolve) => {
      const finish = (result) => {
        clearTimeout(expiry);
        ws.removeEventListener('message', read);
        ws.removeEventListener('close', lost);
        resolve(result);
      };
      const lost = () => finish(null);
      const read = event => {
        let msg;
        try { msg = JSON.parse(event.data); } catch { return; }
        if (msg?.id === id) finish(msg.error ? false : msg.result);
      };
      const expiry = setTimeout(lost, 30000);
      ws.addEventListener('message', read);
      ws.addEventListener('close', lost);
      try {
        if (socket.emit(method, params, {}) === false) finish(false);
      } catch { finish(false); }
    });
  }

  function wrap(vm) {
    if (vm.__lugoMeshWrapped) return;
    vm.__lugoMeshWrapped = true;
    vm.startPrint = async function(filename) {
      if (!this.__lugoMeshUI?.row.isConnected) install();
      const ui = this.__lugoMeshUI;
      if (!ui) return;
      if (!ui.row.isConnected || !ui.dialog.matches('.v-dialog--active')) {
        window.alert(ui.words[4]); return;
      }
      if (pending || ui.sent) {
        if (!ui.sent) ui.note.textContent = ui.words[8];
        return;
      }
      const {input, note, words} = ui;
      const path = selectedPath(this, filename);
      if (!path) { note.textContent = words[1]; return; }
      const before = snapshot(this);
      if (busy(before)) { note.textContent = words[8]; return; }
      ui.path = path;
      ui.rawPath = path.replaceAll(String.fromCharCode(92, 34), '"');
      const socket = this.$socket;
      if (!socket || (socket.instance && socket.instance.readyState !== 1) ||
          !['request','emitAndWait','emit'].some(k => typeof socket[k] === 'function')) {
        note.textContent = words[3];
        return;
      }
      const script = 'SCREEN_MESH_SELECT ENABLE=' + Number(input.checked) +
        (input.checked ? '' : ' LANG=' + (String(this.$i18n?.locale || 'en').match(/^[a-zA-Z_-]{2,16}$/)?.[0] || 'en')) +
        '\nSDCARD_PRINT_FILE FILENAME="' + path + '"';
      note.textContent = words[2];
      pending = ui.sent = input.disabled = true;
      let timer;
      const notify = (index) => {
        note.textContent = words[index];
        if (!ui.row.isConnected || !ui.dialog.matches('.v-dialog--active')) window.alert(words[index]);
      };
      try {
        const reply = send(socket, {script});
        if (reply === false) throw Error('Not sent');
        if (!reply || typeof reply.then !== 'function') {
          notify(4);
          return;
        }
        const timeout = new Promise(resolve => { timer = setTimeout(() => resolve(null), 30000); });
        const result = await Promise.race([reply, timeout]);
        if (result == null) { notify(4); return; }
        if (result === false || result.error) throw Error('RPC rejected');
        const verdict = await verify(this, ui, socket, filename, before);
        if (verdict) { notify(verdict); return; }
      } catch (error) {
        console.error('[LUGOWARE] Print start failed', error);
        notify(3);
        // A failed transport may have delivered the command; require a fresh dialog.
        return;
      } finally {
        clearTimeout(timer);
        pending = false;
        input.disabled = ui.sent;
      }
      note.textContent = '';
      if (this.__lugoMeshUI !== ui || selectedPath(this, filename) !== path || this.$socket !== socket) return;
      this.closeDialog();
      try { await this.$store.dispatch('switchToDashboard'); }
      catch (error) { console.error('[LUGOWARE] Dashboard navigation failed', error); }
    };
  }
  function install() {
    document.querySelectorAll('.v-dialog:not(.v-dialog--active) [data-lugo-mesh]').forEach(row => {
      row.__notice?.remove();
      row.remove();
    });
    document.querySelectorAll('.v-dialog--active').forEach(dialog => {
      if (dialog.querySelector('[data-lugo-mesh]')) return;
      let vm = null;
      for (const el of [dialog, ...dialog.querySelectorAll('*')]) {
        vm = findVm(el); if (vm) break;
      }
      if (!vm) return;
      const actions = dialog.querySelector('.v-card__actions');
      if (!actions) return;
      const locale = String(vm.$i18n?.locale || 'en').toLowerCase();
      const lang = locale.slice(0,2);
      const key = lang === 'jp' ? 'ja' : lang;
      const words = [...(notices[key] || notices.en), ...(progress[key] || progress.en)];
      const retry = {
        ko: '프린터 상태 확인 후 창을 다시 열어 주세요.',
        en: 'Check printer status, then reopen this dialog.',
        es: 'Comprueba la impresora y vuelve a abrir esta ventana.',
        ja: 'プリンターの状態を確認し、この画面を開き直してください。',
        zh: '请确认打印机状态后重新打开此窗口。'
      };
      for (const n of [3,4,6]) words[n] += ' ' + (retry[key] || retry.en);
      const label = words[0];
      const row = document.createElement('label'); row.dataset.lugoMesh = '1';
      row.style.cssText = 'display:flex;align-items:center;justify-content:space-between;padding:8px 24px;gap:16px;cursor:pointer';
      const caption = document.createElement('span'); caption.textContent = label;
      const input = document.createElement('input'); input.type = 'checkbox'; input.checked = true;
      input.setAttribute('role','switch'); input.setAttribute('aria-label', label);
      input.style.cssText = 'width:22px;height:22px;accent-color:#2196f3;cursor:pointer';
      row.append(caption,input); actions.before(row);
      const note = document.createElement('div');
      note.setAttribute('role','alert');
      note.style.cssText='padding:0 24px;white-space:normal;overflow-wrap:anywhere';
      row.__notice = note;
      actions.before(note);
      vm.__lugoMeshUI = {input, note, words, dialog, row, sent:false};
      wrap(vm);
    });
  }
  // Install before Vue handles a click, including a reopen before the next frame.
  document.addEventListener?.('click', event => {
    const actions = event.target.closest?.('.v-dialog--active .v-card__actions');
    if (actions) install();
  }, true);
  let scheduled = false;
  new MutationObserver(() => {
    if (scheduled) return;
    scheduled = true;
    requestAnimationFrame(() => { scheduled = false; install(); });
  }).observe(document.documentElement, {childList:true,subtree:true,attributes:true,attributeFilter:['class']});
  install();
})();
