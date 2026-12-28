window.SmartPrintUI = (() => {
  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : '';
  }

  function showLoading(text = 'Processing...') {
    const el = document.getElementById('spLoadingOverlay');
    const txt = document.getElementById('spLoadingText');
    if (txt) txt.textContent = text;
    if (el) el.classList.add('show');
  }

  function hideLoading() {
    const el = document.getElementById('spLoadingOverlay');
    if (el) el.classList.remove('show');
  }

  function toast(message, variant = 'primary') {
    const container = document.getElementById('spToastContainer');
    if (!container) return;
    const id = 'toast_' + Date.now() + Math.random().toString(16).slice(2, 6);
    const bgMap = {
      primary: 'text-bg-primary',
      success: 'text-bg-success',
      warning: 'text-bg-warning',
      danger: 'text-bg-danger',
    };
    const cls = bgMap[variant] || 'text-bg-dark';
    const html = `
      <div id="${id}" class="toast align-items-center ${cls} border-0 shadow" role="alert" aria-live="assertive" aria-atomic="true">
        <div class="d-flex">
          <div class="toast-body fw-medium">${escapeHtml(message)}</div>
          <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Close"></button>
        </div>
      </div>`;
    container.insertAdjacentHTML('beforeend', html);
    const toastEl = document.getElementById(id);
    const bsToast = new bootstrap.Toast(toastEl, { delay: 4200 });
    bsToast.show();
    toastEl.addEventListener('hidden.bs.toast', () => toastEl.remove());
  }

  function confirmDialog({ title = 'Confirm Action', message = 'Are you sure?', confirmText = 'Confirm', danger = false }) {
    return new Promise((resolve) => {
      const modalEl = document.getElementById('spConfirmModal');
      if (!modalEl) {
        resolve(window.confirm(message));
        return;
      }
      document.getElementById('spConfirmTitle').textContent = title;
      document.getElementById('spConfirmBody').textContent = message;
      const okBtn = document.getElementById('spConfirmOkBtn');
      okBtn.textContent = confirmText;
      okBtn.className = danger ? 'btn btn-danger rounded-3 px-3' : 'btn btn-sp-primary px-3';

      const modal = new bootstrap.Modal(modalEl);
      let settled = false;

      const onConfirm = () => {
        settled = true;
        cleanup();
        modal.hide();
        resolve(true);
      };
      const onHide = () => {
        if (!settled) {
          cleanup();
          resolve(false);
        }
      };
      const cleanup = () => {
        okBtn.removeEventListener('click', onConfirm);
        modalEl.removeEventListener('hidden.bs.modal', onHide);
      };
      okBtn.addEventListener('click', onConfirm);
      modalEl.addEventListener('hidden.bs.modal', onHide);
      modal.show();
    });
  }

  function escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  async function apiJson(url, options = {}) {
    const headers = Object.assign(
      {
        'X-CSRFToken': getCsrfToken(),
        'Content-Type': 'application/json',
      },
      options.headers || {}
    );
    const resp = await fetch(url, Object.assign({}, options, { headers }));
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.error || `Request failed (${resp.status})`);
    }
    return data;
  }

  return { getCsrfToken, showLoading, hideLoading, toast, confirmDialog, escapeHtml, apiJson };
})();

document.addEventListener('click', (e) => {
  const toggleBtn = e.target.closest('[data-toggle-password]');
  if (!toggleBtn) return;
  const targetId = toggleBtn.getAttribute('data-toggle-password');
  const input = document.getElementById(targetId);
  if (!input) return;
  const isPassword = input.type === 'password';
  input.type = isPassword ? 'text' : 'password';
  const icon = toggleBtn.querySelector('i');
  if (icon) {
    icon.classList.toggle('bi-eye', !isPassword);
    icon.classList.toggle('bi-eye-slash', isPassword);
  }
  toggleBtn.setAttribute('aria-label', isPassword ? 'Hide password' : 'Show password');
  toggleBtn.setAttribute('title', isPassword ? 'Hide password' : 'Show password');
});
