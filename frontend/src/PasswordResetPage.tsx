import { useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { errorMessage, requestPasswordReset, resetPassword } from './auth/authApi';
import { useT } from './i18n';

export default function PasswordResetPage() {
  const t = useT();
  const location = useLocation();
  const navigate = useNavigate();
  const resetting = location.pathname === '/reset-password';
  const token = new URLSearchParams(location.search).get('token') ?? '';
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setMessage('');
    setError('');
    if (resetting && password !== confirmation) {
      setError(t('passwordReset.mismatch'));
      return;
    }
    setLoading(true);
    try {
      if (resetting) {
        await resetPassword(token, password);
        setMessage(t('passwordReset.updated'));
      } else {
        await requestPasswordReset(email);
        setMessage(t('passwordReset.requested'));
      }
      if (resetting) {
        window.setTimeout(() => navigate('/login'), 1800);
      }
    } catch (err) {
      setError(errorMessage(err, t('passwordReset.error')));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 px-6">
      <div className="w-full max-w-md rounded-2xl border border-slate-100 bg-white p-8 shadow-sm">
        <h1 className="mb-2 text-center text-3xl font-bold text-slate-900">
          {resetting ? t('passwordReset.chooseTitle') : t('passwordReset.title')}
        </h1>
        <p className="mb-6 text-center text-slate-500">
          {resetting
            ? t('passwordReset.chooseDescription')
            : t('passwordReset.requestDescription')}
        </p>
        {message && <div className="mb-4 rounded-lg bg-green-50 p-3 text-center text-sm text-green-700">{message}</div>}
        {error && <div className="mb-4 rounded-lg bg-red-50 p-3 text-center text-sm text-red-600">{error}</div>}
        {(!resetting || token) && (
          <form onSubmit={handleSubmit} className="space-y-5">
            {resetting ? (
              <>
                <label className="block text-sm font-semibold text-slate-700">
                  {t('passwordReset.newPassword')}
                  <input
                    type="password"
                    required
                    minLength={12}
                    autoComplete="new-password"
                    className="mt-2 w-full rounded-xl border border-slate-200 px-4 py-3"
                    value={password}
                    onChange={(event) => setPassword(event.target.value)}
                  />
                </label>
                <label className="block text-sm font-semibold text-slate-700">
                  {t('passwordReset.confirmPassword')}
                  <input
                    type="password"
                    required
                    minLength={12}
                    autoComplete="new-password"
                    className="mt-2 w-full rounded-xl border border-slate-200 px-4 py-3"
                    value={confirmation}
                    onChange={(event) => setConfirmation(event.target.value)}
                  />
                </label>
              </>
            ) : (
              <label className="block text-sm font-semibold text-slate-700">
                {t('passwordReset.email')}
                <input
                  type="email"
                  required
                  autoComplete="email"
                  className="mt-2 w-full rounded-xl border border-slate-200 px-4 py-3"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                />
              </label>
            )}
            <button
              type="submit"
              disabled={loading}
              className="w-full rounded-xl bg-blue-600 py-3 font-bold text-white hover:bg-blue-700 disabled:opacity-60"
            >
              {loading
                ? t('passwordReset.working')
                : resetting
                  ? t('passwordReset.submit')
                  : t('passwordReset.sendLink')}
            </button>
          </form>
        )}
        {resetting && !token && (
          <p className="mb-4 text-center text-sm text-red-600">{t('passwordReset.invalid')}</p>
        )}
        <div className="mt-6 text-center text-sm text-slate-500">
          <Link to="/login" className="font-semibold text-blue-600 hover:underline">
            {t('passwordReset.back')}
          </Link>
        </div>
      </div>
    </div>
  );
}
