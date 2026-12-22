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
    // Older emit returns void. Use its own success action; never equate enqueue with success.
    const ws = socket.instance;
    const id = socket.messageId;
    if (!Number.isSafeInteger(id) || typeof ws?.addEventListener !== 'function')
      return socket.emit(method, params, {action: 'switchToDashboard'});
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
        if (socket.emit(method, params, {action:'switchToDashboard'}) === false) finish(false);
      } catch { finish(false); }
    });
  }

  function wrap(vm) {
    if (vm.__lugoMeshWrapped) return;
    vm.__lugoMeshWrapped = true;
    vm.startPrint = async function(filename) {
      const ui = this.__lugoMeshUI;
      if (pending || ui.sent || !ui.row.isConnected || !ui.dialog.matches('.v-dialog--active')) return;
      const {input, note, words} = ui;
      const path = selectedPath(this, filename);
      if (!path) { note.textContent = words[1]; return; }
      const socket = this.$socket;
      const legacy = typeof socket?.request !== 'function' && typeof socket?.emitAndWait !== 'function';
      const script = 'SCREEN_MESH_SELECT ENABLE=' + Number(input.checked) +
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
      if (!legacy) {
        try { await this.$store.dispatch('switchToDashboard'); }
        catch (error) { console.error('[LUGOWARE] Dashboard navigation failed', error); }
      }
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
      const words = notices[lang === 'jp' ? 'ja' : lang] || notices.en;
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
  let scheduled = false;
  new MutationObserver(() => {
    if (scheduled) return;
    scheduled = true;
    requestAnimationFrame(() => { scheduled = false; install(); });
  }).observe(document.documentElement, {childList:true,subtree:true,attributes:true,attributeFilter:['class']});
  install();
})();
