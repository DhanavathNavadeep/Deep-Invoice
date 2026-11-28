class DeepScannerController {
  constructor(opts) {
    this.readerId = opts.readerId;
    this.cameraSelect = opts.cameraSelect;
    this.startBtn = opts.startBtn;
    this.stopBtn = opts.stopBtn;
    this.torchBtn = opts.torchBtn;
    this.statusEl = opts.statusEl;
    this.soundToggle = opts.soundToggle;
    this.fileInput = opts.fileInput;
    this.photoBtn = opts.photoBtn;
    this.onScan = opts.onScan;

    this.qr = null;
    this.running = false;
    this.torchOn = false;
    this.lastCode = '';
    this.lastTime = 0;

    if (this.startBtn) this.startBtn.addEventListener('click', () => this.start());
    if (this.stopBtn) this.stopBtn.addEventListener('click', () => this.stop());
    if (this.torchBtn) this.torchBtn.addEventListener('click', () => this.toggleTorch());
    if (this.photoBtn && this.fileInput) {
      this.photoBtn.addEventListener('click', () => this.fileInput.click());
      this.fileInput.addEventListener('change', (e) => {
        const file = e.target.files && e.target.files[0];
        if (file) {
          this.scanImageFile(file);
          this.fileInput.value = '';
        }
      });
    }
    if (this.cameraSelect) {
      this.cameraSelect.addEventListener('change', () => {
        if (this.running) {
          this.stop().then(() => this.start());
        }
      });
    }
  }

  setStatus(msg, level = 'info') {
    if (!this.statusEl) return;
    this.statusEl.className = `alert alert-${level} small py-2 mb-2`;
    this.statusEl.textContent = msg;
    this.statusEl.classList.remove('d-none');
  }

  playBeep() {
    if (this.soundToggle && !this.soundToggle.checked) return;
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.value = 980;
      gain.gain.value = 0.08;
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      setTimeout(() => { osc.stop(); ctx.close(); }, 110);
    } catch (_) {}
  }

  async start() {
    if (typeof Html5Qrcode === 'undefined') {
      this.setStatus('Camera decoder library failed to load. Use manual code entry or search below.', 'warning');
      return;
    }
    if (this.running) return;

    if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      this.setStatus(
        'Live video stream requires HTTPS or localhost. On mobile HTTP, tap "Photo / Image" to snap a QR/barcode photo, or enter the code manually.',
        'warning'
      );
      return;
    }

    try {
      let devices = [];
      try {
        devices = await Html5Qrcode.getCameras();
      } catch (_) {}

      if (this.cameraSelect && devices && devices.length > 0 && this.cameraSelect.options.length <= 1) {
        this.cameraSelect.innerHTML = '';
        let preferredIdx = 0;
        devices.forEach((dev, idx) => {
          const opt = document.createElement('option');
          opt.value = dev.id;
          opt.textContent = dev.label || `Camera ${idx + 1}`;
          if (/back|rear|environment/i.test(dev.label || '')) preferredIdx = idx;
          this.cameraSelect.appendChild(opt);
        });
        this.cameraSelect.selectedIndex = preferredIdx;
      }

      const selectedId = (this.cameraSelect && this.cameraSelect.value) || { facingMode: 'environment' };
      this.qr = new Html5Qrcode(this.readerId);

      const formats = typeof Html5QrcodeSupportedFormats !== 'undefined' ? [
        Html5QrcodeSupportedFormats.QR_CODE,
        Html5QrcodeSupportedFormats.EAN_13,
        Html5QrcodeSupportedFormats.EAN_8,
        Html5QrcodeSupportedFormats.UPC_A,
        Html5QrcodeSupportedFormats.UPC_E,
        Html5QrcodeSupportedFormats.CODE_128,
        Html5QrcodeSupportedFormats.CODE_39,
      ] : undefined;

      await this.qr.start(
        selectedId,
        { fps: 10, qrbox: { width: 250, height: 170 }, formatsToSupport: formats },
        (decodedText, decodedResult) => {
          const now = Date.now();
          if (decodedText === this.lastCode && now - this.lastTime < 1500) return;
          this.lastCode = decodedText;
          this.lastTime = now;
          this.playBeep();
          const fmtName = decodedResult?.result?.format?.formatName || '';
          if (typeof window.deepTrackEvent === 'function') {
            window.deepTrackEvent('qr_barcode_scanned', { format: fmtName || 'unknown' });
          }
          if (this.onScan) this.onScan(decodedText, fmtName);
        },
        () => {}
      );

      this.running = true;
      if (this.startBtn) this.startBtn.classList.add('d-none');
      if (this.stopBtn) this.stopBtn.classList.remove('d-none');
      if (this.torchBtn) this.torchBtn.classList.remove('d-none');
      this.setStatus('Camera active. Point at a QR code or retail barcode.', 'success');
    } catch (err) {
      this.setStatus(`Camera permission denied or unavailable (${err?.message || err}). Use manual code entry below.`, 'warning');
    }
  }

  async toggleTorch() {
    if (!this.qr || !this.running) return;
    try {
      const caps = this.qr.getRunningTrackCameraCapabilities();
      if (caps && caps.torchFeature && caps.torchFeature().isSupported()) {
        this.torchOn = !this.torchOn;
        await caps.torchFeature().apply(this.torchOn);
        if (this.torchBtn) this.torchBtn.classList.toggle('btn-warning', this.torchOn);
      } else {
        this.setStatus('Flashlight is not supported on this camera.', 'info');
      }
    } catch (_) {
      this.setStatus('Flashlight control is unavailable on this browser.', 'info');
    }
  }

  async scanImageFile(file) {
    if (typeof Html5Qrcode === 'undefined') {
      this.setStatus('Scanner library unavailable. Enter the code manually below.', 'warning');
      return;
    }
    if (this.running) {
      await this.stop();
    }
    try {
      this.setStatus('Decoding QR / barcode from image...', 'info');
      const qrFile = new Html5Qrcode(this.readerId);
      let decodedText = '';
      let fmtName = 'IMAGE';
      if (typeof qrFile.scanFileV2 === 'function') {
        const res = await qrFile.scanFileV2(file, false);
        decodedText = res?.decodedText || '';
        fmtName = res?.result?.format?.formatName || 'IMAGE';
      } else {
        decodedText = await qrFile.scanFile(file, false);
      }
      try { await qrFile.clear(); } catch (_) {}
      if (decodedText) {
        this.playBeep();
        if (typeof window.deepTrackEvent === 'function') {
          window.deepTrackEvent('qr_barcode_scanned', { format: fmtName });
        }
        this.setStatus(`Decoded (${fmtName}): ${decodedText}`, 'success');
        if (this.onScan) this.onScan(decodedText, fmtName);
      } else {
        this.setStatus('Could not detect a QR code or barcode in that image. Try a clearer photo or enter manually.', 'warning');
      }
    } catch (_) {
      this.setStatus('No QR code or barcode found in that photo. Ensure good lighting or enter code manually.', 'warning');
    }
  }

  async stop() {
    if (this.qr && this.running) {
      try {
        await this.qr.stop();
        await this.qr.clear();
      } catch (_) {}
    }
    this.running = false;
    this.torchOn = false;
    if (this.startBtn) this.startBtn.classList.remove('d-none');
    if (this.stopBtn) this.stopBtn.classList.add('d-none');
    if (this.torchBtn) {
      this.torchBtn.classList.add('d-none');
      this.torchBtn.classList.remove('btn-warning');
    }
  }
}
window.DeepScannerController = DeepScannerController;
