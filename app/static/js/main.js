document.addEventListener('DOMContentLoaded', () => {
  // Restore Dark/Light Mode preference
  const root = document.documentElement;
  const savedTheme = localStorage.getItem('di_theme') || 'light';
  root.setAttribute('data-theme', savedTheme);
  const themeBtn = document.getElementById('themeToggleBtn');
  const syncThemeIcon = () => {
    if (!themeBtn) return;
    const isDark = root.getAttribute('data-theme') === 'dark';
    themeBtn.innerHTML = isDark ? '<i class="bi bi-sun-fill text-warning"></i>' : '<i class="bi bi-moon-stars"></i>';
    themeBtn.setAttribute('title', isDark ? 'Switch to Light Mode' : 'Switch to Dark Mode');
  };
  syncThemeIcon();
  if (themeBtn) {
    themeBtn.addEventListener('click', () => {
      const next = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
      root.setAttribute('data-theme', next);
      localStorage.setItem('di_theme', next);
      syncThemeIcon();
    });
  }

  // Collapsible Desktop Sidebar
  const sidebar = document.getElementById('desktopSidebar');
  const sidebarBtn = document.getElementById('sidebarCollapseBtn');
  if (sidebar && localStorage.getItem('di_sidebar_collapsed') === '1') {
    sidebar.classList.add('collapsed');
  }
  if (sidebar && sidebarBtn) {
    sidebarBtn.addEventListener('click', () => {
      sidebar.classList.toggle('collapsed');
      localStorage.setItem('di_sidebar_collapsed', sidebar.classList.contains('collapsed') ? '1' : '0');
    });
  }

  // Password show/hide toggle (always masked by default & re-masked on submit)
  document.querySelectorAll('.toggle-password-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const targetId = btn.getAttribute('data-target');
      const input = targetId ? document.getElementById(targetId) : null;
      if (!input) return;
      const isHidden = input.type === 'password';
      input.type = isHidden ? 'text' : 'password';
      btn.setAttribute('aria-label', isHidden ? 'Hide password' : 'Show password');
      btn.innerHTML = isHidden ? '<i class="bi bi-eye-slash"></i>' : '<i class="bi bi-eye"></i>';
    });
  });

  document.querySelectorAll('form').forEach((form) => {
    form.addEventListener('submit', () => {
      form.querySelectorAll('.toggle-password-btn').forEach((btn) => {
        const targetId = btn.getAttribute('data-target');
        const input = targetId ? document.getElementById(targetId) : null;
        if (input && input.type !== 'password') {
          input.type = 'password';
          btn.innerHTML = '<i class="bi bi-eye"></i>';
        }
      });
    });
  });

  // Loading indicator on form submit
  const loader = document.getElementById('globalLoader');
  document.querySelectorAll('form[data-loading="true"]').forEach((form) => {
    form.addEventListener('submit', () => {
      if (loader && form.checkValidity()) {
        loader.classList.add('active');
      }
    });
  });

  // Confirmation prompt before destructive actions
  document.querySelectorAll('form[data-confirm]').forEach((form) => {
    form.addEventListener('submit', (e) => {
      const msg = form.getAttribute('data-confirm') || 'Are you sure you want to proceed?';
      if (!window.confirm(msg)) {
        e.preventDefault();
        if (loader) loader.classList.remove('active');
      }
    });
  });

  // Replay official logo entrance animation cleanly
  const replayBtn = document.getElementById('replayLogoAnimBtn');
  const welcomeStage = document.getElementById('logoWelcomeStage');
  if (replayBtn && welcomeStage) {
    replayBtn.addEventListener('click', () => {
      welcomeStage.querySelectorAll('.logo-anim-frame, .logo-progress-fill').forEach((el) => {
        el.style.animation = 'none';
        void el.offsetWidth;
        el.style.animation = '';
      });
    });
  }

  // Show Bootstrap Toasts automatically
  document.querySelectorAll('.toast.auto-show').forEach((el) => {
    try {
      const t = bootstrap.Toast.getOrCreateInstance(el, { delay: 5000 });
      t.show();
    } catch (_) {}
  });

  // Auto-dismiss non-error flash alerts gently after 6 seconds
  setTimeout(() => {
    document.querySelectorAll('.alert-autoclose').forEach((el) => {
      try {
        const bsAlert = bootstrap.Alert.getOrCreateInstance(el);
        bsAlert.close();
      } catch (_) {}
    });
  }, 6000);

  // Declarative Firebase Analytics event tracking hook
  document.querySelectorAll('[data-track-event]').forEach((el) => {
    const evtName = el.getAttribute('data-track-event');
    const evtLabel = el.getAttribute('data-track-label') || '';
    const domEvt = el.tagName === 'FORM' ? 'submit' : 'click';
    el.addEventListener(domEvt, () => {
      if (typeof window.deepTrackEvent === 'function' && evtName) {
        window.deepTrackEvent(evtName, evtLabel ? { label: evtLabel } : {});
      }
    });
  });
});
