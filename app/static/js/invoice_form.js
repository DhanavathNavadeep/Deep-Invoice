document.addEventListener('DOMContentLoaded', () => {
  const form = document.getElementById('invoiceForm');
  if (!form) return;

  const itemsBody = document.getElementById('invoiceItemsBody');
  const addRowBtn = document.getElementById('addLineItemBtn');
  const customerSelect = document.getElementById('customerSelect');
  const gstToggle = document.getElementById('gstEnabledToggle');
  const placeOfSupplyInput = document.getElementById('placeOfSupplyInput');
  const currencySelect = document.getElementById('currencySelect');
  const invoiceDiscountInput = document.getElementById('invoiceDiscountInput');
  const sellerState = (form.dataset.sellerState || '').trim().toLowerCase();

  const CURRENCY_SYMBOLS = { INR: '₹', USD: '$', EUR: '€', GBP: '£' };

  function fmtMoney(val) {
    const cur = (currencySelect?.value || 'INR').toUpperCase();
    const sym = CURRENCY_SYMBOLS[cur] || '₹';
    const num = Number(val || 0);
    return sym + num.toLocaleString(cur === 'INR' ? 'en-IN' : 'en-US', {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  }

  function updateGstVisibility() {
    const enabled = gstToggle && gstToggle.checked;
    document.querySelectorAll('.gst-only-section').forEach((el) => {
      el.classList.toggle('d-none', !enabled);
    });
    recalcAll();
  }

  function bindRowEvents(row) {
    const productSelect = row.querySelector('.item-product-select');
    if (productSelect) {
      productSelect.addEventListener('change', () => {
        const opt = productSelect.selectedOptions[0];
        if (opt && opt.value) {
          row.querySelector('.item-product-id').value = opt.value;
          row.querySelector('.item-code').value = opt.dataset.code || '';
          row.querySelector('.item-hsn').value = opt.dataset.hsn || '';
          row.querySelector('.item-desc').value = opt.dataset.desc || opt.textContent.trim();
          row.querySelector('.item-price').value = opt.dataset.price || '0.00';
          row.querySelector('.item-tax').value = opt.dataset.tax || '0.00';
        } else {
          row.querySelector('.item-product-id').value = '';
        }
        checkStockAlerts();
        recalcAll();
      });
    }

    row.querySelectorAll('.calc-trigger').forEach((input) => {
      input.addEventListener('input', () => {
        checkStockAlerts();
        recalcAll();
      });
    });

    const removeBtn = row.querySelector('.remove-row-btn');
    if (removeBtn) {
      removeBtn.addEventListener('click', () => {
        if (itemsBody.querySelectorAll('tr.invoice-item-row').length <= 1) {
          row.querySelector('.item-desc').value = '';
          row.querySelector('.item-qty').value = '1';
          row.querySelector('.item-price').value = '0.00';
          row.querySelector('.item-discount').value = '0';
          row.querySelector('.item-tax').value = form.dataset.defaultTax || '0';
          recalcAll();
          return;
        }
        row.remove();
        checkStockAlerts();
        recalcAll();
      });
    }
  }

  function recalcAll() {
    const isGst = gstToggle && gstToggle.checked;
    const pos = (placeOfSupplyInput?.value || document.getElementById('customerStateInput')?.value || sellerState).trim().toLowerCase();
    const isInterState = isGst && sellerState && pos && sellerState !== pos;

    let subtotal = 0;
    let lineDiscTotal = 0;
    let rawTaxableTotal = 0;
    const rowsData = [];

    itemsBody.querySelectorAll('tr.invoice-item-row').forEach((row) => {
      const qty = Math.max(0, parseFloat(row.querySelector('.item-qty')?.value || '0'));
      const price = Math.max(0, parseFloat(row.querySelector('.item-price')?.value || '0'));
      const discPct = Math.min(100, Math.max(0, parseFloat(row.querySelector('.item-discount')?.value || '0')));
      const taxRate = Math.min(100, Math.max(0, parseFloat(row.querySelector('.item-tax')?.value || '0')));

      const gross = qty * price;
      const discAmt = gross * (discPct / 100);
      const taxable = Math.max(0, gross - discAmt);

      subtotal += gross;
      lineDiscTotal += discAmt;
      rawTaxableTotal += taxable;
      rowsData.push({ row, taxable, taxRate });
    });

    const invDisc = Math.min(rawTaxableTotal, Math.max(0, parseFloat(invoiceDiscountInput?.value || '0')));
    let cgstTotal = 0;
    let sgstTotal = 0;
    let igstTotal = 0;
    let taxTotal = 0;
    let netTaxableTotal = 0;

    rowsData.forEach((item) => {
      const share = rawTaxableTotal > 0 ? invDisc * (item.taxable / rawTaxableTotal) : 0;
      const netTaxable = Math.max(0, item.taxable - share);
      const itemTax = netTaxable * (item.taxRate / 100);
      const lineTotal = netTaxable + itemTax;

      netTaxableTotal += netTaxable;
      taxTotal += itemTax;
      if (isGst) {
        if (isInterState) {
          igstTotal += itemTax;
        } else {
          cgstTotal += itemTax / 2;
          sgstTotal += itemTax / 2;
        }
      }
      const totalEl = item.row.querySelector('.item-line-total');
      if (totalEl) totalEl.textContent = fmtMoney(lineTotal);
    });

    const grandTotal = netTaxableTotal + taxTotal;
    const setTxt = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = fmtMoney(val);
    };
    setTxt('sumSubtotal', subtotal);
    setTxt('sumDiscount', lineDiscTotal + invDisc);
    setTxt('sumTaxable', netTaxableTotal);
    setTxt('sumCgst', cgstTotal);
    setTxt('sumSgst', sgstTotal);
    setTxt('sumIgst', igstTotal);
    setTxt('sumTax', taxTotal);
    setTxt('sumGrandTotal', grandTotal);

    const supplyBadge = document.getElementById('gstSupplyBadge');
    if (supplyBadge) {
      if (!isGst) {
        supplyBadge.textContent = 'Non-GST Invoice';
      } else if (isInterState) {
        supplyBadge.textContent = 'Inter-State Supply (IGST)';
      } else {
        supplyBadge.textContent = 'Intra-State Supply (CGST + SGST)';
      }
    }
  }

  if (addRowBtn && itemsBody) {
    addRowBtn.addEventListener('click', () => {
      const templateRow = itemsBody.querySelector('tr.invoice-item-row');
      if (!templateRow) return;
      const clone = templateRow.cloneNode(true);
      clone.querySelectorAll('input').forEach((inp) => {
        if (inp.classList.contains('item-qty')) inp.value = '1';
        else if (inp.classList.contains('item-price')) inp.value = '0.00';
        else if (inp.classList.contains('item-discount')) inp.value = '0';
        else if (inp.classList.contains('item-tax')) inp.value = form.dataset.defaultTax || '0';
        else inp.value = '';
      });
      const sel = clone.querySelector('select');
      if (sel) sel.selectedIndex = 0;
      const tot = clone.querySelector('.item-line-total');
      if (tot) tot.textContent = fmtMoney(0);
      itemsBody.appendChild(clone);
      bindRowEvents(clone);
      recalcAll();
    });
  }

  if (customerSelect) {
    customerSelect.addEventListener('change', () => {
      const opt = customerSelect.selectedOptions[0];
      if (!opt || !opt.value) return;
      const setVal = (id, val) => {
        const el = document.getElementById(id);
        if (el) el.value = val || '';
      };
      setVal('customerNameInput', opt.dataset.name);
      setVal('customerBusinessInput', opt.dataset.business);
      setVal('customerPhoneInput', opt.dataset.phone);
      setVal('customerEmailInput', opt.dataset.email);
      setVal('customerAddressInput', opt.dataset.address);
      setVal('customerStateInput', opt.dataset.state);
      setVal('customerGstinInput', opt.dataset.gstin);
      if (placeOfSupplyInput && !placeOfSupplyInput.value && opt.dataset.state) {
        placeOfSupplyInput.value = opt.dataset.state;
      }
      recalcAll();
    });
  }

  if (gstToggle) gstToggle.addEventListener('change', updateGstVisibility);
  if (placeOfSupplyInput) placeOfSupplyInput.addEventListener('change', recalcAll);
  if (currencySelect) currencySelect.addEventListener('change', recalcAll);
  if (invoiceDiscountInput) invoiceDiscountInput.addEventListener('input', recalcAll);

  const allowOverselling = form.dataset.allowOverselling === '1';
  const csrfToken = form.dataset.csrf || '';
  const lookupUrl = form.dataset.lookupUrl || '/scanner/api/lookup';
  const searchUrl = form.dataset.searchUrl || '/scanner/api/search';
  const quickCreateUrl = form.dataset.quickCreateUrl || '/scanner/api/quick-create';
  const scannedCodesContainer = document.getElementById('scannedCodesContainer');
  const stockAlertEl = document.getElementById('invoiceStockAlert');
  const itemCatalogueMap = {};

  itemsBody.querySelectorAll('tr.invoice-item-row:first-child .item-product-select option').forEach((opt) => {
    if (!opt.value) return;
    itemCatalogueMap[String(opt.value)] = {
      id: Number(opt.value),
      name: opt.textContent.trim(),
      product_code: opt.dataset.code || '',
      hsn_sac: opt.dataset.hsn || '',
      description: opt.dataset.desc || opt.textContent.trim(),
      unit_price: parseFloat(opt.dataset.price || '0'),
      tax_rate: parseFloat(opt.dataset.tax || '0'),
      item_type: opt.dataset.type || 'product',
      track_inventory: opt.dataset.track === '1',
      stock_quantity: parseFloat(opt.dataset.stock || '0'),
      unit_of_measurement: opt.dataset.unit || 'pcs',
    };
  });

  function checkStockAlerts() {
    if (!stockAlertEl) return;
    if (allowOverselling) {
      stockAlertEl.classList.add('d-none');
      return;
    }
    const warnings = [];
    const totalsByProd = {};
    itemsBody.querySelectorAll('tr.invoice-item-row').forEach((row) => {
      const pid = row.querySelector('.item-product-id')?.value;
      if (!pid || !itemCatalogueMap[pid]) return;
      const qty = parseFloat(row.querySelector('.item-qty')?.value || '0');
      totalsByProd[pid] = (totalsByProd[pid] || 0) + qty;
    });
    Object.entries(totalsByProd).forEach(([pid, totalQty]) => {
      const meta = itemCatalogueMap[pid];
      if (meta && meta.item_type !== 'service' && meta.track_inventory && totalQty > meta.stock_quantity) {
        warnings.push(`${meta.name}: requested ${totalQty} ${meta.unit_of_measurement}, available ${meta.stock_quantity} ${meta.unit_of_measurement}`);
      }
    });
    if (warnings.length > 0) {
      stockAlertEl.innerHTML = `<i class="bi bi-exclamation-triangle-fill me-1"></i> <strong>Stock Warning:</strong> ${warnings.join(' | ')}`;
      stockAlertEl.classList.remove('d-none');
    } else {
      stockAlertEl.classList.add('d-none');
    }
  }

  function ensureOptionInSelects(item) {
    const idStr = String(item.id);
    itemCatalogueMap[idStr] = {
      id: item.id,
      name: item.name,
      product_code: item.product_code || '',
      hsn_sac: item.hsn_sac || '',
      description: item.description ? `${item.name} - ${item.description}` : item.name,
      unit_price: parseFloat(item.unit_price || 0),
      tax_rate: parseFloat(item.tax_rate || 0),
      item_type: item.item_type || 'product',
      track_inventory: Boolean(item.track_inventory),
      stock_quantity: parseFloat(item.stock_quantity || 0),
      unit_of_measurement: item.unit_of_measurement || 'pcs',
    };
    itemsBody.querySelectorAll('.item-product-select').forEach((sel) => {
      let exists = false;
      for (let i = 0; i < sel.options.length; i += 1) {
        if (sel.options[i].value === idStr) { exists = true; break; }
      }
      if (!exists) {
        const opt = document.createElement('option');
        opt.value = idStr;
        opt.textContent = item.name;
        opt.dataset.code = item.product_code || '';
        opt.dataset.hsn = item.hsn_sac || '';
        opt.dataset.desc = item.description ? `${item.name} - ${item.description}` : item.name;
        opt.dataset.price = String(item.unit_price ?? '0.00');
        opt.dataset.tax = String(item.tax_rate ?? '0');
        opt.dataset.type = item.item_type || 'product';
        opt.dataset.track = item.track_inventory ? '1' : '0';
        opt.dataset.stock = String(item.stock_quantity ?? '0');
        opt.dataset.unit = item.unit_of_measurement || 'pcs';
        sel.appendChild(opt);
      }
    });
  }

  function recordScannedCodeInput(code) {
    if (!scannedCodesContainer || !code) return;
    const inp = document.createElement('input');
    inp.type = 'hidden';
    inp.name = 'scanned_codes[]';
    inp.value = String(code).slice(0, 255);
    scannedCodesContainer.appendChild(inp);
  }

  function addOrIncrementScannedItem(item, qtyToAdd = 1, scannedCode = '') {
    ensureOptionInSelects(item);
    const qty = Math.max(0.001, parseFloat(qtyToAdd || 1));
    const idStr = String(item.id);
    const fullDesc = item.description && !item.description.startsWith(item.name)
      ? `${item.name} - ${item.description}`
      : (item.description || item.name);

    let targetRow = null;
    itemsBody.querySelectorAll('tr.invoice-item-row').forEach((row) => {
      if (!targetRow && row.querySelector('.item-product-id')?.value === idStr) {
        targetRow = row;
      }
    });

    if (targetRow) {
      const qtyInput = targetRow.querySelector('.item-qty');
      const cur = parseFloat(qtyInput?.value || '0');
      qtyInput.value = String(Number((cur + qty).toFixed(3)));
    } else {
      const firstRow = itemsBody.querySelector('tr.invoice-item-row');
      const firstDesc = firstRow?.querySelector('.item-desc')?.value.trim();
      const firstPid = firstRow?.querySelector('.item-product-id')?.value.trim();
      if (firstRow && !firstDesc && !firstPid) {
        targetRow = firstRow;
      } else if (firstRow) {
        targetRow = firstRow.cloneNode(true);
        itemsBody.appendChild(targetRow);
        bindRowEvents(targetRow);
      }
      if (targetRow) {
        targetRow.querySelector('.item-product-id').value = idStr;
        targetRow.querySelector('.item-code').value = item.product_code || '';
        const sel = targetRow.querySelector('.item-product-select');
        if (sel) sel.value = idStr;
        targetRow.querySelector('.item-desc').value = fullDesc;
        const hsnEl = targetRow.querySelector('.item-hsn');
        if (hsnEl) hsnEl.value = item.hsn_sac || '';
        targetRow.querySelector('.item-qty').value = String(qty);
        targetRow.querySelector('.item-price').value = String(Number(item.unit_price || 0).toFixed(2));
        targetRow.querySelector('.item-discount').value = '0';
        targetRow.querySelector('.item-tax').value = String(item.tax_rate ?? (form.dataset.defaultTax || '0'));
      }
    }

    if (scannedCode) recordScannedCodeInput(scannedCode);
    checkStockAlerts();
    recalcAll();
  }

  // Auto-load Scan-to-Cart items if redirected from Scanner Hub (?from_cart=1)
  if (new URLSearchParams(window.location.search).get('from_cart') === '1') {
    try {
      const rawCart = localStorage.getItem('di_scan_cart');
      if (rawCart) {
        const parsed = JSON.parse(rawCart);
        if (Array.isArray(parsed) && parsed.length > 0) {
          parsed.forEach((entry) => {
            addOrIncrementScannedItem(entry, entry.qty || 1, entry.scanned_code || entry.qr_identifier || entry.barcode_number || entry.product_code || '');
          });
          localStorage.removeItem('di_scan_cart');
        }
      }
    } catch (_) {}
  }

  // Smart Invoice Scanner & Manual Search Modal
  const modalEl = document.getElementById('invoiceScannerModal');
  if (modalEl && typeof bootstrap !== 'undefined') {
    const modal = new bootstrap.Modal(modalEl);
    const titleEl = document.getElementById('invScannerModalTitle');
    const subEl = document.getElementById('invScannerModalSub');
    const manualCodeForm = document.getElementById('invManualCodeForm');
    const manualCodeInput = document.getElementById('invManualCodeInput');
    const searchInput = document.getElementById('invManualSearchInput');
    const searchBtn = document.getElementById('invManualSearchBtn');
    const searchResultsEl = document.getElementById('invSearchResults');
    const matchedPanel = document.getElementById('invMatchedPanel');
    const notFoundPanel = document.getElementById('invNotFoundPanel');
    const matchedTypeEl = document.getElementById('invMatchedType');
    const matchedNameEl = document.getElementById('invMatchedName');
    const matchedMetaEl = document.getElementById('invMatchedMeta');
    const matchedPriceEl = document.getElementById('invMatchedPrice');
    const matchedStockWarnEl = document.getElementById('invMatchedStockWarn');
    const matchedQtyInput = document.getElementById('invMatchedQty');
    const addMatchedBtn = document.getElementById('invAddMatchedBtn');
    const unknownCodeEl = document.getElementById('invUnknownCode');
    const qcSaveBtn = document.getElementById('invQcSaveBtn');

    let activeFilterType = '';
    let activeMatchedItem = null;
    let activeScannedCode = '';
    let searchTimer = null;

    const scannerCtrl = typeof DeepScannerController !== 'undefined'
      ? new DeepScannerController({
          readerId: 'invReaderBox',
          cameraSelect: document.getElementById('invCameraSelect'),
          startBtn: document.getElementById('invStartCamBtn'),
          stopBtn: document.getElementById('invStopCamBtn'),
          torchBtn: document.getElementById('invTorchBtn'),
          photoBtn: document.getElementById('invPhotoScanBtn'),
          fileInput: document.getElementById('invFileInput'),
          statusEl: document.getElementById('invCamStatus'),
          onScan: (code, fmtName) => performCodeLookup(code, fmtName),
        })
      : null;

    function showMatchedItem(item, codeUsed) {
      activeMatchedItem = item;
      activeScannedCode = codeUsed || item.qr_identifier || item.barcode_number || item.product_code || '';
      notFoundPanel.classList.add('d-none');
      matchedPanel.classList.remove('d-none');
      matchedTypeEl.textContent = (item.item_type || 'product').toUpperCase();
      matchedNameEl.textContent = item.name;
      const stockTxt = item.item_type === 'service'
        ? 'Service item'
        : `Stock: ${item.stock_quantity} ${item.unit_of_measurement || 'pcs'}`;
      matchedMetaEl.textContent = `Code: ${item.product_code || item.barcode_number || item.qr_identifier || '-'} • ${stockTxt} • Tax ${item.tax_rate}%`;
      matchedPriceEl.textContent = fmtMoney(item.unit_price);
      matchedQtyInput.value = '1';

      if (item.item_type !== 'service' && item.track_inventory && Number(item.stock_quantity) <= 0 && !allowOverselling) {
        matchedStockWarnEl.textContent = 'Out of stock (overselling is disabled in Business Settings).';
        matchedStockWarnEl.classList.remove('d-none');
      } else {
        matchedStockWarnEl.classList.add('d-none');
      }
    }

    async function performCodeLookup(code, detectedFormat = '') {
      const clean = (code || '').trim();
      if (!clean) return;
      try {
        const res = await fetch(lookupUrl, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
          body: JSON.stringify({
            code: clean,
            scan_mode: activeFilterType === 'service' ? 'service_qr' : 'invoice_scan',
            item_type: activeFilterType || '',
            detected_format: detectedFormat,
          }),
        });
        const data = await res.json();
        if (!res.ok || data.valid === false) {
          matchedPanel.classList.add('d-none');
          notFoundPanel.classList.add('d-none');
          if (scannerCtrl) scannerCtrl.setStatus(data.error || 'Invalid code format.', 'danger');
          return;
        }
        if (data.found && data.item) {
          showMatchedItem(data.item, clean);
        } else {
          matchedPanel.classList.add('d-none');
          notFoundPanel.classList.remove('d-none');
          unknownCodeEl.textContent = data.code || clean;
        }
      } catch (_) {
        if (scannerCtrl) scannerCtrl.setStatus('Network error looking up code.', 'danger');
      }
    }

    async function runManualSearch() {
      const q = (searchInput?.value || '').trim();
      const params = new URLSearchParams({ q, item_type: activeFilterType });
      try {
        const res = await fetch(`${searchUrl}?${params.toString()}`);
        const data = await res.json();
        const items = data.items || [];
        if (items.length === 0) {
          searchResultsEl.innerHTML = '<div class="p-3 text-muted text-center">No matching products or services found.</div>';
          return;
        }
        searchResultsEl.innerHTML = '';
        items.forEach((it) => {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'list-group-item list-group-item-action d-flex justify-content-between align-items-center py-2';
          const leftDiv = document.createElement('div');
          const titleDiv = document.createElement('div');
          titleDiv.className = 'fw-semibold text-navy';
          titleDiv.textContent = it.name;
          const subDiv = document.createElement('div');
          subDiv.className = 'text-muted';
          subDiv.style.fontSize = '.75rem';
          subDiv.textContent = `${(it.item_type || 'product').toUpperCase()} • ${it.product_code || it.barcode_number || it.qr_identifier || '-'}`;
          leftDiv.appendChild(titleDiv);
          leftDiv.appendChild(subDiv);
          const priceSpan = document.createElement('span');
          priceSpan.className = 'fw-bold text-primary';
          priceSpan.textContent = fmtMoney(it.unit_price);
          btn.appendChild(leftDiv);
          btn.appendChild(priceSpan);
          btn.addEventListener('click', () => {
            showMatchedItem(it, '');
          });
          searchResultsEl.appendChild(btn);
        });
      } catch (_) {}
    }

    function openScannerModal(mode) {
      matchedPanel.classList.add('d-none');
      notFoundPanel.classList.add('d-none');
      activeMatchedItem = null;
      if (mode === 'product') {
        activeFilterType = 'product';
        titleEl.innerHTML = '<i class="bi bi-upc-scan me-2 text-electric"></i>Scan Product Barcode / QR';
        subEl.textContent = 'Scan product barcode or QR code, or enter code manually.';
      } else if (mode === 'service') {
        activeFilterType = 'service';
        titleEl.innerHTML = '<i class="bi bi-briefcase me-2 text-electric"></i>Scan Service QR Code';
        subEl.textContent = 'Scan service QR code or pick from saved services.';
      } else {
        activeFilterType = '';
        titleEl.innerHTML = '<i class="bi bi-search me-2 text-electric"></i>Search Products & Services Manually';
        subEl.textContent = 'Search by product name, service name, SKU, barcode, or HSN/SAC.';
      }
      modal.show();
      runManualSearch();
      setTimeout(() => {
        if (mode === 'manual') searchInput?.focus();
        else manualCodeInput?.focus();
      }, 250);
    }

    document.getElementById('scanProductBtn')?.addEventListener('click', () => openScannerModal('product'));
    document.getElementById('scanServiceBtn')?.addEventListener('click', () => openScannerModal('service'));
    document.getElementById('searchManualBtn')?.addEventListener('click', () => openScannerModal('manual'));

    manualCodeForm?.addEventListener('submit', (e) => {
      e.preventDefault();
      performCodeLookup(manualCodeInput?.value || '');
    });

    searchBtn?.addEventListener('click', runManualSearch);
    searchInput?.addEventListener('input', () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(runManualSearch, 200);
    });

    addMatchedBtn?.addEventListener('click', () => {
      if (!activeMatchedItem) return;
      const qty = parseFloat(matchedQtyInput?.value || '1');
      if (!allowOverselling && activeMatchedItem.item_type !== 'service' && activeMatchedItem.track_inventory && qty > Number(activeMatchedItem.stock_quantity)) {
        matchedStockWarnEl.textContent = `Insufficient stock: requested ${qty}, available ${activeMatchedItem.stock_quantity}.`;
        matchedStockWarnEl.classList.remove('d-none');
        return;
      }
      addOrIncrementScannedItem(activeMatchedItem, qty, activeScannedCode);
      modal.hide();
    });

    qcSaveBtn?.addEventListener('click', async () => {
      const code = (unknownCodeEl?.textContent || '').trim();
      const name = document.getElementById('invQcName')?.value.trim();
      const price = document.getElementById('invQcPrice')?.value.trim();
      const tax = document.getElementById('invQcTax')?.value.trim() || '18';
      const stock = document.getElementById('invQcStock')?.value.trim() || '0';
      if (!name || !price) return;
      const qcItemType = activeFilterType || 'product';
      const isNumericBarcode = /^\d{6,14}$/.test(code);
      const payload = {
        item_type: qcItemType,
        name,
        unit_price: price,
        tax_rate: tax,
        track_inventory: qcItemType === 'product',
        stock_quantity: stock,
      };
      if (isNumericBarcode) {
        payload.barcode_number = code;
      } else if (code) {
        payload.qr_identifier = code;
      }
      try {
        const res = await fetch(quickCreateUrl, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (res.ok && data.ok && data.item) {
          addOrIncrementScannedItem(data.item, 1, code);
          modal.hide();
        } else if (scannerCtrl) {
          scannerCtrl.setStatus(data.error || 'Could not save quick item.', 'danger');
        }
      } catch (_) {}
    });

    modalEl.addEventListener('hidden.bs.modal', () => {
      if (scannerCtrl) scannerCtrl.stop();
    });
  }

  itemsBody.querySelectorAll('tr.invoice-item-row').forEach(bindRowEvents);
  updateGstVisibility();
  checkStockAlerts();
});
