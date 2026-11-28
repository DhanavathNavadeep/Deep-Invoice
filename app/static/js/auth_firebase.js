import {
  getAuth,
  GoogleAuthProvider,
  signInWithPopup,
  signInWithRedirect,
  getRedirectResult,
  RecaptchaVerifier,
  signInWithPhoneNumber,
} from "https://www.gstatic.com/firebasejs/13.4.0/firebase-auth.js";

function showAuthError(msg) {
  const el = document.getElementById('firebaseAuthStatus');
  if (!el) return;
  el.className = 'alert alert-warning small py-2 mb-3';
  el.textContent = msg;
  el.classList.remove('d-none');
}

function showAuthSuccess(msg) {
  const el = document.getElementById('firebaseAuthStatus');
  if (!el) return;
  el.className = 'alert alert-info small py-2 mb-3';
  el.textContent = msg;
  el.classList.remove('d-none');
}

function humanizeFirebaseError(err) {
  const code = err?.code || '';
  if (code === 'auth/unauthorized-domain') {
    return `Domain "${window.location.hostname}" is not authorized yet in Firebase Console (Authentication -> Settings -> Authorized domains). Add this domain or use Email / Mobile Password login below.`;
  }
  if (code === 'auth/operation-not-allowed') {
    return 'Enable Google and Phone Sign-In under Firebase Console -> Authentication -> Sign-in method, or use Email / Mobile Password login below.';
  }
  if (code === 'auth/popup-closed-by-user') {
    return 'Google sign-in popup was closed before finishing.';
  }
  if (code === 'auth/invalid-phone-number') {
    return 'Enter a valid phone number with country code (e.g., +919876543210).';
  }
  if (code === 'auth/invalid-verification-code') {
    return 'Invalid OTP code. Please check and try again.';
  }
  return err?.message || 'Authentication failed. Try Email or Mobile Password login.';
}

async function exchangeTokenWithBackend(user) {
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content
    || document.querySelector('input[name="csrf_token"]')?.value
    || '';
  const endpoint = document.getElementById('firebaseAuthBridge')?.dataset.authUrl || '/auth/firebase';
  const idToken = await user.getIdToken();

  const res = await fetch(endpoint, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-CSRFToken': csrf,
    },
    body: JSON.stringify({ id_token: idToken }),
  });
  const data = await res.json();
  if (res.ok && data.ok) {
    if (typeof window.deepTrackEvent === 'function') {
      window.deepTrackEvent('firebase_login_success', { provider: data.provider || 'firebase' });
    }
    window.location.href = data.redirect || '/dashboard/';
  } else {
    showAuthError(data.error || 'Could not complete sign-in on server.');
  }
}

document.addEventListener('DOMContentLoaded', () => {
  const fbApp = window.deepFirebaseApp;
  if (!fbApp) return;

  const auth = getAuth(fbApp);
  auth.useDeviceLanguage();

  // Complete mobile signInWithRedirect return flow automatically if present
  getRedirectResult(auth)
    .then(async (result) => {
      if (result && result.user) {
        showAuthSuccess('Verifying Google sign-in...');
        await exchangeTokenWithBackend(result.user);
      }
    })
    .catch((err) => {
      if (err && err.code && err.code !== 'auth/no-current-user') {
        showAuthError(humanizeFirebaseError(err));
      }
    });

  // Google Sign-In button (works on Desktop Popup + Mobile Redirect fallback)
  document.querySelectorAll('.google-signin-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const provider = new GoogleAuthProvider();
      provider.setCustomParameters({ prompt: 'select_account' });
      try {
        showAuthSuccess('Opening Google Sign-In...');
        const res = await signInWithPopup(auth, provider);
        if (res && res.user) {
          await exchangeTokenWithBackend(res.user);
        }
      } catch (err) {
        if (err?.code === 'auth/popup-blocked' || /Mobi|Android|iPhone/i.test(navigator.userAgent)) {
          try {
            await signInWithRedirect(auth, provider);
            return;
          } catch (redirErr) {
            showAuthError(humanizeFirebaseError(redirErr));
            return;
          }
        }
        showAuthError(humanizeFirebaseError(err));
      }
    });
  });

  // Mobile Phone OTP Sign-In (Firebase Phone Auth)
  const sendOtpBtn = document.getElementById('sendPhoneOtpBtn');
  const verifyOtpBtn = document.getElementById('verifyPhoneOtpBtn');
  const otpPhoneInput = document.getElementById('otpPhoneInput');
  const otpCodeInput = document.getElementById('otpCodeInput');
  const otpCodeGroup = document.getElementById('otpCodeGroup');

  let recaptchaVerifier = null;
  let confirmationResult = null;

  if (sendOtpBtn && otpPhoneInput) {
    sendOtpBtn.addEventListener('click', async () => {
      let phone = (otpPhoneInput.value || '').trim().replace(/[\s()-]/g, '');
      if (!phone) {
        showAuthError('Enter your mobile phone number.');
        return;
      }
      if (/^\d{10}$/.test(phone)) phone = `+91${phone}`;
      else if (/^\d{8,15}$/.test(phone) && !phone.startsWith('+')) phone = `+${phone}`;

      try {
        if (!recaptchaVerifier) {
          recaptchaVerifier = new RecaptchaVerifier(auth, 'phoneRecaptchaContainer', { size: 'invisible' });
        }
        showAuthSuccess(`Sending OTP to ${phone}...`);
        confirmationResult = await signInWithPhoneNumber(auth, phone, recaptchaVerifier);
        if (otpCodeGroup) otpCodeGroup.classList.remove('d-none');
        otpCodeInput?.focus();
        showAuthSuccess(`OTP sent to ${phone}. Enter the 6-digit code below.`);
      } catch (err) {
        showAuthError(humanizeFirebaseError(err));
      }
    });
  }

  if (verifyOtpBtn && otpCodeInput) {
    verifyOtpBtn.addEventListener('click', async () => {
      if (!confirmationResult) {
        showAuthError('Please request an OTP first.');
        return;
      }
      const code = (otpCodeInput.value || '').trim();
      if (code.length < 6) {
        showAuthError('Enter the 6-digit OTP code.');
        return;
      }
      try {
        showAuthSuccess('Verifying OTP...');
        const cred = await confirmationResult.confirm(code);
        if (cred && cred.user) {
          await exchangeTokenWithBackend(cred.user);
        }
      } catch (err) {
        showAuthError(humanizeFirebaseError(err));
      }
    });
  }
});
