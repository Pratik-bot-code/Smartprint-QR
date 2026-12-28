window.SmartPrintPhotoStudio = (() => {
  let activeCallback = null;

  const modalEl = document.getElementById('spPhotoStudioModal');
  const presetEl = document.getElementById('studioPreset');
  const brightEl = document.getElementById('studioBright');
  const contrastEl = document.getElementById('studioContrast');

  if (presetEl) {
    presetEl.addEventListener('change', () => {
      const isCustom = presetEl.value === 'custom';
      document.getElementById('studioCustomWWrap').classList.toggle('d-none', !isCustom);
      document.getElementById('studioCustomHWrap').classList.toggle('d-none', !isCustom);
    });
  }
  if (brightEl) {
    brightEl.addEventListener('input', () => {
      document.getElementById('studioBrightVal').textContent = brightEl.value;
    });
  }
  if (contrastEl) {
    contrastEl.addEventListener('input', () => {
      document.getElementById('studioContrastVal').textContent = contrastEl.value;
    });
  }

  const applyBtn = document.getElementById('btnApplyPhotoStudio');
  if (applyBtn) {
    applyBtn.addEventListener('click', async () => {
      const docId = document.getElementById('studioDocId').value;
      if (!docId) return;
      SmartPrintUI.showLoading('Applying Photo Studio edits...');
      try {
        const copiesVal = document.getElementById('studioCopies').value;
        const res = await SmartPrintUI.apiJson(`/documents/api/${docId}/photo-studio/`, {
          method: 'POST',
          body: JSON.stringify({
            preset_code: presetEl.value,
            custom_width_mm: document.getElementById('studioCustomW').value,
            custom_height_mm: document.getElementById('studioCustomH').value,
            sheet_layout: document.getElementById('studioSheet').value,
            copies_on_sheet: copiesVal ? parseInt(copiesVal, 10) : null,
            bg_color: document.getElementById('studioBg').value,
            rotation_degrees: parseInt(document.getElementById('studioRotate').value, 10),
            brightness: parseFloat(brightEl.value),
            contrast: parseFloat(contrastEl.value),
            scan_enhance: document.getElementById('studioScanEnhance').checked,
          }),
        });
        document.getElementById('studioPreviewImg').src = `${res.document.preview_url}&t=${Date.now()}`;
        if (activeCallback) activeCallback(res.document);
        SmartPrintUI.toast('Print-ready photo output generated!', 'success');
      } catch (err) {
        SmartPrintUI.toast(err.message, 'danger');
      } finally {
        SmartPrintUI.hideLoading();
      }
    });
  }

  function openForDoc(doc, onUpdated) {
    activeCallback = onUpdated;
    document.getElementById('studioDocId').value = doc.id;
    document.getElementById('studioPreviewImg').src = `${doc.preview_url}&t=${Date.now()}`;
    new bootstrap.Modal(modalEl).show();
  }

  return { openForDoc };
})();
