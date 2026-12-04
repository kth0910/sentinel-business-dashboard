// Sentinel Workspace sign-in: company id -> password -> session. The server checks the id and password against the
// company work-management system (a few local test accounts sign in with their e-mail instead), so there is no
// sign-up, social/passkey/SSO sign-in, login code, MFA, demo or password reset here.
// The id travels in the `email` field of checkSignInMethods/signInWithEmail (the server accepts an id or an e-mail).
import { useEffect, useRef, useState } from 'react';
import { api } from '../../lib/api.ts';
import { useSession } from '../../lib/store/session.ts';
import { Icon } from '../../components/Icon.tsx';
import { t } from '../shell/i18n.ts';
import { AddAccountBar } from '../shell/accounts.tsx';
import './icons.tsx';
import './auth.css';

type Step = 'email' | 'password';

const LOGIN_ID_RE = /^\S+$/;
const ID_REQUIRED = '아이디를 입력해 주세요.';
const NOT_REGISTERED = '등록되지 않은 계정입니다. 아이디를 확인하거나 관리자에게 문의해 주세요.';
const ID_HINT = '회사 업무관리시스템 아이디와 비밀번호로 로그인합니다.';

export function LoginPage() {
  const [step, setStep] = useState<Step>('email');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const emailRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    document.title = `Sentinel Workspace - ${t('lp.auth.log_in', 'Log in')}`;
  }, []);

  const reset = () => {
    setStep('email');
    setPassword('');
    setError(null);
    setTimeout(() => emailRef.current?.focus(), 0);
  };

  const submitEmail = async () => {
    setError(null);
    const addr = email.trim();
    if (!LOGIN_ID_RE.test(addr)) {
      setError(ID_REQUIRED);
      return;
    }
    setBusy(true);
    try {
      const opts = await api('checkSignInMethods', { email: addr });
      if (opts.passwordSignIn) setStep('password');
      else setError(NOT_REGISTERED);
    } catch (e: any) {
      setError(e?.message || NOT_REGISTERED);
    } finally {
      setBusy(false);
    }
  };

  const login = async () => {
    setError(null);
    setBusy(true);
    try {
      await api('signInWithEmail', { email: email.trim(), password });
      await useSession.getState().load();
    } catch (e: any) {
      setError(e?.message || t('lp.auth.incorrect_password', 'Incorrect password.'));
    } finally {
      setBusy(false);
    }
  };

  const submitLabel = step === 'password' ? t('lp.auth.log_in', 'Log in') : t('lp.auth.continue', 'Continue');

  return (
    <div className="nc-auth">
      <main className="nc-auth-main">
        <div className="nc-auth-col">
          <div className="nc-auth-center">
            <div className="nc-auth-spacer-top" />
            <Icon name="litpage" size={40} className="nc-auth-logo" />
            <div className="nc-auth-heading">
              <h1>Sentinel Workspace</h1>
              <h2>{t('lp.auth.sign_in_to_keep_working_in', 'Sign in to keep working in Sentinel Workspace')}</h2>
            </div>
            <div className="lit-login nc-auth-login">
              <form
                noValidate
                onSubmit={(e) => {
                  e.preventDefault();
                  if (busy) return;
                  if (step === 'email') void submitEmail();
                  else void login();
                }}
              >
                <label className="nc-auth-label" htmlFor="login-id">아이디</label>
                <div className={`nc-auth-field ${step !== 'email' ? 'locked' : ''}`}>
                  <input
                    ref={emailRef}
                    id="login-id"
                    type="text"
                    autoComplete="username"
                    autoCapitalize="none"
                    spellCheck={false}
                    aria-describedby="login-id-hint"
                    autoFocus
                    readOnly={step !== 'email'}
                    placeholder="아이디 입력..."
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                  />
                  {email && (
                    <div role="button" aria-label={t('lp.auth.clear_input', 'Clear Input')} className="nc-auth-clear" onClick={() => { setEmail(''); reset(); }}>
                      <Icon name="xMarkCircleFill" size={20} />
                    </div>
                  )}
                </div>
                <div id="login-id-hint" className="nc-auth-hint">{ID_HINT}</div>
                {step === 'password' && (
                  <>
                    <label className="nc-auth-label second" htmlFor="password">{t('lp.auth.password', 'Password')}</label>
                    <div className="nc-auth-field">
                      <input
                        id="password"
                        type="password"
                        autoFocus
                        autoComplete="current-password"
                        placeholder={t('lp.auth.enter_your_password', 'Type your password...')}
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                      />
                    </div>
                  </>
                )}
                <button className="nc-auth-submit" type="submit" disabled={busy}>
                  {busy ? <span className="nc-auth-spinner" /> : submitLabel}
                </button>
              </form>
              {error && <div role="alert" className="nc-auth-error">{error}</div>}
            </div>
            <div className="nc-auth-spacer-bottom" />
          </div>
        </div>
      </main>
      <AddAccountBar />
    </div>
  );
}
