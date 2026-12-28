(() => {
  const cfg = window.SMARTPRINT_SHOP_CONFIG;
  if (!cfg) return;

  const state = {
    docs: Array.isArray(cfg.initialDocs) ? cfg.initialDocs : [],
    configs: {}, // docId -> print config
    quote: null,
    idempotencyKey: 'idem_' + Date.now() + '_' + Math.random().toString(36).slice(2, 10),
  };

  function defaultConfigFor(doc) {
    const isPhoto = doc.is_passport_or_photo_edit;
    const has4x6 = cfg.paperSizes.some((p) => p.code === 'PHOTO_4X6');
    const paperSize = (isPhoto && has4x6) ? 'PHOTO_4X6' : (cfg.paperSizes[0]?.code || 'A4');
    const isPhotoPaper = paperSize.startsWith('PHOTO_');
    return {
      document_id: doc.id,
      paper_size: paperSize,
      paper_type: isPhotoPaper ? 'glossy_photo' : 'standard',
      color_mode: (doc.file_type !== 'pdf' || isPhoto) ? 'color' : 'bw',
      duplex_mode: 'single',
      orientation: 'portrait',
      copies: 1,
      page_selection_mode: 'all',
      page_range_text: '',
      pages_per_sheet: 1,
      extra_services: [],
    };
  }

  state.docs.forEach((d) => { state.configs[d.id] = defaultConfigFor(d); });

  const dropzone = document.getElementById('spDropzone');
  const fileInput = document.getElementById('spFileInput');
  const docsList = document.getElementById('spDocumentsList');
  const emptyHint = document.getElementById('spEmptyDocsHint');
  const btnGoStep2 = document.getElementById('btnGoStep2');

  function goStep(stepNum) {
    [1, 2, 3].forEach((n) => {
      document.getElementById(`step${n}Section`).classList.toggle('d-none', n !== stepNum);
      const pill = document.querySelector(`[data-step-pill="${n}"]`);
      if (pill) {
        pill.classList.remove('active', 'completed');
        if (n === stepNum) pill.classList.add('active');
        else if (n < stepNum) pill.classList.add('completed');
      }
    });
    if (stepNum === 2) renderConfigCards();
    if (stepNum === 3) renderReviewTable();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function formatBytes(bytes) {
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1048576) return (bytes / 1024).toFixed(1) + ' KB';
    return (bytes / 1048576).toFixed(2) + ' MB';
  }

  function renderDocs() {
    docsList.innerHTML = '';
    emptyHint.classList.toggle('d-none', state.docs.length > 0);
    btnGoStep2.disabled = state.docs.length === 0;

    state.docs.forEach((doc) => {
      if (!state.configs[doc.id]) state.configs[doc.id] = defaultConfigFor(doc);
      const meta = doc.file_type === 'pdf'
        ? `${doc.page_count} page(s) • ${formatBytes(doc.file_size_bytes)}`
        : `${doc.image_width || '?'} x ${doc.image_height || '?'} px • ${formatBytes(doc.file_size_bytes)}`;

      const card = document.createElement('div');
      card.className = 'border rounded-3 p-3 bg-white d-flex flex-column flex-sm-row align-items-sm-center justify-content-between gap-3';
      card.innerHTML = `
        <div class="d-flex align-items-center gap-3">
          <img src="${SmartPrintUI.escapeHtml(doc.preview_url)}&t=${Date.now()}" alt="Preview" class="sp-doc-thumb cursor-pointer" data-preview-doc="${doc.id}">
          <div>
            <div class="fw-bold sp-navy-text text-break">${SmartPrintUI.escapeHtml(doc.original_filename)}</div>
            <div class="small text-muted">${SmartPrintUI.escapeHtml(meta)}</div>
            ${doc.is_passport_or_photo_edit ? '<span class="badge badge-soft-primary mt-1">Photo Studio Ready</span>' : ''}
          </div>
        </div>
        <div class="d-flex flex-wrap gap-2">
          <button type="button" class="btn btn-sm btn-sp-outline" data-preview-doc="${doc.id}" title="Preview">
            <i class="bi bi-eye"></i>
          </button>
          <button type="button" class="btn btn-sm btn-sp-outline" data-rotate-doc="${doc.id}" title="Rotate 90°">
            <i class="bi bi-arrow-clockwise"></i> Rotate
          </button>
          <button type="button" class="btn btn-sm btn-sp-outline" data-studio-doc="${doc.id}">
            <i class="bi bi-camera"></i> Photo Studio
          </button>
          <button type="button" class="btn btn-sm btn-outline-danger rounded-3" data-delete-doc="${doc.id}" title="Remove">
            <i class="bi bi-trash"></i>
          </button>
        </div>`;
      docsList.appendChild(card);
    });
    refreshQuote();
  }

  function renderConfigCards() {
    const container = document.getElementById('spConfigList');
    container.innerHTML = '';

    state.docs.forEach((doc) => {
      const c = state.configs[doc.id];
      const paperObj = cfg.paperSizes.find((p) => p.code === c.paper_size) || { supports_duplex: true };
      const isPhotoPaper = c.paper_size.startsWith('PHOTO_');

      const el = document.createElement('div');
      el.className = 'border rounded-4 p-3 bg-light';
      el.innerHTML = `
        <div class="d-flex align-items-center justify-content-between mb-3">
          <div>
            <div class="fw-bold sp-navy-text">${SmartPrintUI.escapeHtml(doc.original_filename)}</div>
            <div class="small text-muted">${doc.page_count} page(s) detected</div>
          </div>
          <span class="badge bg-white text-primary border" id="itemTotal_${doc.id}">Calculating...</span>
        </div>
        <div class="row g-2">
          <div class="col-6 col-md-4">
            <label class="form-label small fw-semibold mb-1">Paper Size</label>
            <select class="form-select form-select-sm rounded-3" data-cfg-field="paper_size" data-doc-id="${doc.id}">
              ${cfg.paperSizes.map((p) => `<option value="${p.code}" ${p.code === c.paper_size ? 'selected' : ''}>${SmartPrintUI.escapeHtml(p.name)}</option>`).join('')}
            </select>
          </div>
          <div class="col-6 col-md-4">
            <label class="form-label small fw-semibold mb-1">Paper Type</label>
            <select class="form-select form-select-sm rounded-3" data-cfg-field="paper_type" data-doc-id="${doc.id}">
              ${isPhotoPaper ? `
                <option value="glossy_photo" ${c.paper_type === 'glossy_photo' ? 'selected' : ''}>Glossy Photo</option>
                <option value="matte_photo" ${c.paper_type === 'matte_photo' ? 'selected' : ''}>Matte Photo</option>
              ` : `
                <option value="standard" ${c.paper_type === 'standard' ? 'selected' : ''}>Standard (75-80 GSM)</option>
                <option value="thick_bond" ${c.paper_type === 'thick_bond' ? 'selected' : ''}>Heavy / Bond (100+ GSM)</option>
              `}
            </select>
          </div>
          <div class="col-6 col-md-4">
            <label class="form-label small fw-semibold mb-1">Colour Mode</label>
            <select class="form-select form-select-sm rounded-3" data-cfg-field="color_mode" data-doc-id="${doc.id}">
              ${!isPhotoPaper ? `<option value="bw" ${c.color_mode === 'bw' ? 'selected' : ''}>Black &amp; White</option>` : ''}
              <option value="color" ${c.color_mode === 'color' ? 'selected' : ''}>Full Colour</option>
            </select>
          </div>
          <div class="col-6 col-md-3">
            <label class="form-label small fw-semibold mb-1">Print Sides</label>
            <select class="form-select form-select-sm rounded-3" data-cfg-field="duplex_mode" data-doc-id="${doc.id}" ${!paperObj.supports_duplex ? 'disabled' : ''}>
              <option value="single" ${c.duplex_mode === 'single' ? 'selected' : ''}>Single-Sided</option>
              ${paperObj.supports_duplex ? `<option value="double" ${c.duplex_mode === 'double' ? 'selected' : ''}>Double-Sided</option>` : ''}
            </select>
          </div>
          <div class="col-6 col-md-3">
            <label class="form-label small fw-semibold mb-1">Orientation</label>
            <select class="form-select form-select-sm rounded-3" data-cfg-field="orientation" data-doc-id="${doc.id}">
              <option value="portrait" ${c.orientation === 'portrait' ? 'selected' : ''}>Portrait</option>
              <option value="landscape" ${c.orientation === 'landscape' ? 'selected' : ''}>Landscape</option>
            </select>
          </div>
          <div class="col-6 col-md-3">
            <label class="form-label small fw-semibold mb-1">Copies</label>
            <input type="number" min="1" max="1000" value="${c.copies}" class="form-control form-control-sm rounded-3" data-cfg-field="copies" data-doc-id="${doc.id}">
          </div>
          <div class="col-6 col-md-3">
            <label class="form-label small fw-semibold mb-1">Pages / Sheet</label>
            <select class="form-select form-select-sm rounded-3" data-cfg-field="pages_per_sheet" data-doc-id="${doc.id}">
              ${[1, 2, 4, 6, 9].map((n) => `<option value="${n}" ${Number(c.pages_per_sheet) === n ? 'selected' : ''}>${n} per sheet</option>`).join('')}
            </select>
          </div>
          <div class="col-6 col-md-4">
            <label class="form-label small fw-semibold mb-1">Page Selection</label>
            <select class="form-select form-select-sm rounded-3" data-cfg-field="page_selection_mode" data-doc-id="${doc.id}">
              <option value="all" ${c.page_selection_mode === 'all' ? 'selected' : ''}>All Pages (1-${doc.page_count})</option>
              <option value="range" ${c.page_selection_mode === 'range' ? 'selected' : ''}>Custom Range (e.g. 1-3, 5)</option>
              <option value="odd" ${c.page_selection_mode === 'odd' ? 'selected' : ''}>Odd Pages Only</option>
              <option value="even" ${c.page_selection_mode === 'even' ? 'selected' : ''}>Even Pages Only</option>
            </select>
          </div>
          <div class="col-6 col-md-4 ${c.page_selection_mode === 'range' ? '' : 'd-none'}" id="rangeWrap_${doc.id}">
            <label class="form-label small fw-semibold mb-1">Page Numbers</label>
            <input type="text" value="${SmartPrintUI.escapeHtml(c.page_range_text)}" placeholder="e.g. 1-3, 5" class="form-control form-control-sm rounded-3" data-cfg-field="page_range_text" data-doc-id="${doc.id}">
          </div>
          ${cfg.extraServices.length ? `
          <div class="col-12 mt-2">
            <div class="small fw-semibold mb-1">Optional Finishing Services:</div>
            <div class="d-flex flex-wrap gap-3">
              ${cfg.extraServices.map((s) => `
                <label class="form-check-label small">
                  <input type="checkbox" class="form-check-input me-1" data-extra-code="${s.code}" data-doc-id="${doc.id}" ${c.extra_services.includes(s.code) ? 'checked' : ''}>
                  ${SmartPrintUI.escapeHtml(s.name)} (₹${s.price})
                </label>`).join('')}
            </div>
          </div>` : ''}
        </div>`;
      container.appendChild(el);
    });
    refreshQuote();
  }

  let quoteTimer = null;
  function refreshQuote() {
    clearTimeout(quoteTimer);
    quoteTimer = setTimeout(_doRefreshQuote, 180);
  }

  async function _doRefreshQuote() {
    const breakdownEl = document.getElementById('spPriceBreakdown');
    const totalEl = document.getElementById('spGrandTotalDisplay');
    if (state.docs.length === 0) {
      breakdownEl.innerHTML = '<div class="text-muted">Upload files to see live pricing.</div>';
      totalEl.textContent = '₹0.00';
      state.quote = null;
      return;
    }

    const itemsPayload = state.docs.map((d) => state.configs[d.id]);
    try {
      const data = await SmartPrintUI.apiJson(cfg.quoteUrl, {
        method: 'POST',
        body: JSON.stringify({ items: itemsPayload }),
      });
      state.quote = data;
      data.items.forEach((it) => {
        const badge = document.getElementById(`itemTotal_${it.document_id}`);
        if (badge) badge.textContent = `${it.total_physical_sheets} sheet(s) • ₹${it.line_total}`;
      });
      const s = data.summary;
      breakdownEl.innerHTML = `
        <div class="d-flex justify-content-between mb-1"><span>Documents</span><span>${data.items.length} file(s)</span></div>
        <div class="d-flex justify-content-between mb-1"><span>Physical Sheets / Sides</span><span>${s.total_physical_sheets} / ${s.total_printed_sides}</span></div>
        <div class="d-flex justify-content-between mb-1"><span>Items Subtotal</span><span>₹${s.items_subtotal}</span></div>
        ${Number(s.discount_amount) > 0 ? `<div class="d-flex justify-content-between mb-1 text-success"><span>Discount (${s.applied_discount_percentage}%)</span><span>-₹${s.discount_amount}</span></div>` : ''}
        ${Number(s.minimum_order_adjustment) > 0 ? `<div class="d-flex justify-content-between mb-1"><span>Min. Order Adjustment</span><span>+₹${s.minimum_order_adjustment}</span></div>` : ''}
        ${Number(s.tax_amount) > 0 ? `<div class="d-flex justify-content-between mb-1"><span>Tax (${s.tax_percentage}%)</span><span>+₹${s.tax_amount}</span></div>` : ''}
      `;
      totalEl.textContent = `₹${s.grand_total}`;
    } catch (err) {
      breakdownEl.innerHTML = `<div class="text-danger">${SmartPrintUI.escapeHtml(err.message)}</div>`;
    }
  }

  function renderReviewTable() {
    const tbody = document.getElementById('spReviewTableBody');
    tbody.innerHTML = '';
    const qItems = state.quote?.items || [];
    state.docs.forEach((doc) => {
      const c = state.configs[doc.id];
      const q = qItems.find((x) => x.document_id === doc.id);
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td class="fw-semibold">${SmartPrintUI.escapeHtml(doc.original_filename)}</td>
        <td>${c.paper_size} • ${c.color_mode === 'color' ? 'Colour' : 'B&W'} • ${c.duplex_mode} • ${c.copies} copy(s) • ${c.pages_per_sheet}/sheet</td>
        <td class="text-end">${q ? q.total_physical_sheets : '-'}</td>
        <td class="text-end fw-bold">₹${q ? q.line_total : '-'}</td>
      `;
      tbody.appendChild(tr);
    });
  }

  // Upload via XMLHttpRequest for live progress indicator
  function uploadSingleFile(file) {
    return new Promise((resolve, reject) => {
      const wrap = document.getElementById('spUploadProgressWrap');
      const nameEl = document.getElementById('spUploadFilename');
      const pctEl = document.getElementById('spUploadPercent');
      const barEl = document.getElementById('spUploadBar');

      wrap.classList.remove('d-none');
      nameEl.textContent = `Uploading ${file.name}...`;
      pctEl.textContent = '0%';
      barEl.style.width = '0%';

      const xhr = new XMLHttpRequest();
      xhr.open('POST', cfg.uploadUrl, true);
      xhr.setRequestHeader('X-CSRFToken', SmartPrintUI.getCsrfToken());

      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable) {
          const pct = Math.round((ev.loaded / ev.total) * 100);
          pctEl.textContent = pct + '%';
          barEl.style.width = pct + '%';
        }
      };

      xhr.onload = () => {
        wrap.classList.add('d-none');
        let data = {};
        try { data = JSON.parse(xhr.responseText); } catch (e) {}
        if (xhr.status >= 200 && xhr.status < 300 && data.document) {
          resolve(data.document);
        } else {
          reject(new Error(data.error || `Upload failed (${xhr.status})`));
        }
      };
      xhr.onerror = () => {
        wrap.classList.add('d-none');
        reject(new Error('Network error while uploading file.'));
      };

      const form = new FormData();
      form.append('file', file);
      xhr.send(form);
    });
  }

  async function handleFiles(fileList) {
    for (const file of fileList) {
      try {
        const doc = await uploadSingleFile(file);
        state.docs.push(doc);
        state.configs[doc.id] = defaultConfigFor(doc);
        renderDocs();
        SmartPrintUI.toast(`Uploaded ${doc.original_filename}`, 'success');
      } catch (err) {
        SmartPrintUI.toast(err.message, 'danger');
      }
    }
  }

  dropzone.addEventListener('click', () => fileInput.click());
  fileInput.addEventListener('change', (e) => {
    if (e.target.files.length) handleFiles(e.target.files);
    e.target.value = '';
  });
  dropzone.addEventListener('dragover', (e) => { e.preventDefault(); dropzone.classList.add('drag-over'); });
  dropzone.addEventListener('dragleave', () => dropzone.classList.remove('drag-over'));
  dropzone.addEventListener('drop', (e) => {
    e.preventDefault();
    dropzone.classList.remove('drag-over');
    if (e.dataTransfer.files.length) handleFiles(e.dataTransfer.files);
  });

  // Document card button delegation
  docsList.addEventListener('click', async (e) => {
    const previewBtn = e.target.closest('[data-preview-doc]');
    if (previewBtn) {
      const doc = state.docs.find((d) => d.id === previewBtn.dataset.previewDoc);
      if (doc) {
        document.getElementById('spPreviewTitle').textContent = doc.original_filename;
        document.getElementById('spPreviewImage').src = `${doc.preview_url}&t=${Date.now()}`;
        new bootstrap.Modal(document.getElementById('spPreviewModal')).show();
      }
      return;
    }

    const rotBtn = e.target.closest('[data-rotate-doc]');
    if (rotBtn) {
      const id = rotBtn.dataset.rotateDoc;
      SmartPrintUI.showLoading('Rotating document...');
      try {
        const res = await SmartPrintUI.apiJson(`/documents/api/${id}/rotate/`, {
          method: 'POST',
          body: JSON.stringify({ degrees: 90 }),
        });
        const idx = state.docs.findIndex((d) => d.id === id);
        if (idx >= 0) state.docs[idx] = res.document;
        renderDocs();
      } catch (err) {
        SmartPrintUI.toast(err.message, 'danger');
      } finally {
        SmartPrintUI.hideLoading();
      }
      return;
    }

    const studioBtn = e.target.closest('[data-studio-doc]');
    if (studioBtn && window.SmartPrintPhotoStudio) {
      const doc = state.docs.find((d) => d.id === studioBtn.dataset.studioDoc);
      if (doc) {
        window.SmartPrintPhotoStudio.openForDoc(doc, (updatedDoc) => {
          const idx = state.docs.findIndex((d) => d.id === updatedDoc.id);
          if (idx >= 0) {
            state.docs[idx] = updatedDoc;
            state.configs[updatedDoc.id] = defaultConfigFor(updatedDoc);
          }
          renderDocs();
        });
      }
      return;
    }

    const delBtn = e.target.closest('[data-delete-doc]');
    if (delBtn) {
      const id = delBtn.dataset.deleteDoc;
      const ok = await SmartPrintUI.confirmDialog({
        title: 'Remove Uploaded File',
        message: 'Delete this file from your print order?',
        confirmText: 'Remove',
        danger: true,
      });
      if (!ok) return;
      try {
        await SmartPrintUI.apiJson(`/documents/api/${id}/delete/`, { method: 'DELETE' });
        state.docs = state.docs.filter((d) => d.id !== id);
        delete state.configs[id];
        renderDocs();
      } catch (err) {
        SmartPrintUI.toast(err.message, 'danger');
      }
    }
  });

  // Config input delegation
  document.getElementById('spConfigList').addEventListener('change', (e) => {
    const target = e.target;
    const docId = target.dataset.docId;
    if (!docId || !state.configs[docId]) return;

    if (target.dataset.cfgField) {
      const field = target.dataset.cfgField;
      state.configs[docId][field] = target.value;
      if (field === 'paper_size') {
        const isPhotoPaper = target.value.startsWith('PHOTO_');
        state.configs[docId].paper_type = isPhotoPaper ? 'glossy_photo' : 'standard';
        if (isPhotoPaper) {
          state.configs[docId].color_mode = 'color';
          state.configs[docId].duplex_mode = 'single';
        }
        renderConfigCards();
        return;
      }
      if (field === 'page_selection_mode') {
        const wrap = document.getElementById(`rangeWrap_${docId}`);
        if (wrap) wrap.classList.toggle('d-none', target.value !== 'range');
      }
      refreshQuote();
    } else if (target.dataset.extraCode) {
      const code = target.dataset.extraCode;
      const arr = state.configs[docId].extra_services;
      if (target.checked && !arr.includes(code)) arr.push(code);
      if (!target.checked) state.configs[docId].extra_services = arr.filter((x) => x !== code);
      refreshQuote();
    }
  });

  document.getElementById('spConfigList').addEventListener('input', (e) => {
    if (e.target.dataset.cfgField === 'page_range_text' || e.target.dataset.cfgField === 'copies') {
      const docId = e.target.dataset.docId;
      state.configs[docId][e.target.dataset.cfgField] = e.target.value;
      refreshQuote();
    }
  });

  // ID Card Sheet Modal
  document.getElementById('btnOpenIdLayoutModal').addEventListener('click', () => {
    if (state.docs.length === 0) {
      SmartPrintUI.toast('Please upload your ID card front/back image first.', 'warning');
      return;
    }
    const frontSel = document.getElementById('idFrontDoc');
    const backSel = document.getElementById('idBackDoc');
    frontSel.innerHTML = state.docs.map((d) => `<option value="${d.id}">${SmartPrintUI.escapeHtml(d.original_filename)}</option>`).join('');
    backSel.innerHTML = '<option value="">None (Front side only)</option>' +
      state.docs.map((d) => `<option value="${d.id}">${SmartPrintUI.escapeHtml(d.original_filename)}</option>`).join('');
    new bootstrap.Modal(document.getElementById('spIdLayoutModal')).show();
  });

  document.getElementById('btnCreateIdSheet').addEventListener('click', async () => {
    const frontId = document.getElementById('idFrontDoc').value;
    const backId = document.getElementById('idBackDoc').value || null;
    const sheetLayout = document.getElementById('idSheetLayout').value;
    SmartPrintUI.showLoading('Creating ID Card print sheet...');
    try {
      const res = await SmartPrintUI.apiJson(cfg.idLayoutUrl, {
        method: 'POST',
        body: JSON.stringify({ front_doc_id: frontId, back_doc_id: backId, sheet_layout: sheetLayout }),
      });
      const idx = state.docs.findIndex((d) => d.id === res.document.id);
      if (idx >= 0) state.docs[idx] = res.document;
      if (backId && backId !== frontId) {
        // Keep back doc or let user remove if combined; leave it optional
      }
      bootstrap.Modal.getInstance(document.getElementById('spIdLayoutModal')).hide();
      renderDocs();
      SmartPrintUI.toast('ID Card print sheet created!', 'success');
    } catch (err) {
      SmartPrintUI.toast(err.message, 'danger');
    } finally {
      SmartPrintUI.hideLoading();
    }
  });

  // Navigation
  btnGoStep2.addEventListener('click', () => goStep(2));
  document.getElementById('btnBackStep1').addEventListener('click', () => goStep(1));
  document.getElementById('btnBackStep1Bottom').addEventListener('click', () => goStep(1));
  document.getElementById('btnGoStep3').addEventListener('click', () => goStep(3));
  document.getElementById('btnBackStep2').addEventListener('click', () => goStep(2));
  document.getElementById('btnBackStep2Bottom').addEventListener('click', () => goStep(2));

  // Order Submit
  document.getElementById('spCheckoutForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const payRadio = document.querySelector('input[name="payment_method"]:checked');
    if (!payRadio) {
      SmartPrintUI.toast('Please select a payment method.', 'warning');
      return;
    }
    SmartPrintUI.showLoading('Submitting your print order...');
    try {
      const res = await SmartPrintUI.apiJson(cfg.submitOrderUrl, {
        method: 'POST',
        body: JSON.stringify({
          customer_name: document.getElementById('custName').value,
          customer_phone: document.getElementById('custPhone').value,
          customer_email: document.getElementById('custEmail').value,
          customer_notes: document.getElementById('custNotes').value,
          payment_method: payRadio.value,
          idempotency_key: state.idempotencyKey,
          items: state.docs.map((d) => state.configs[d.id]),
        }),
      });
      window.location.href = res.tracking_url;
    } catch (err) {
      SmartPrintUI.hideLoading();
      SmartPrintUI.toast(err.message, 'danger');
    }
  });

  renderDocs();
})();
