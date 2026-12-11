import { useEffect, useState } from 'react';
import { getAuditEvents } from './data/api';
import type { AuditEvent } from './data/types';
import { errorMessage } from './auth/authApi';
import { useT } from './i18n';

export default function AuditLog() {
  const t = useT();
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    getAuditEvents()
      .then(setEvents)
      .catch((cause: unknown) => setError(errorMessage(cause, t('audit.loadError'))))
      .finally(() => setLoading(false));
  }, [t]);

  return (
    <div className="p-6 md:p-8">
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-slate-900">{t('audit.title')}</h1>
        <p className="mt-1 text-sm text-slate-500">{t('audit.subtitle')}</p>
      </div>
      {error && <p role="alert" className="mb-4 rounded-lg bg-red-50 p-3 text-sm text-red-700">{error}</p>}
      {loading ? (
        <p className="text-slate-500">{t('audit.loading')}</p>
      ) : events.length === 0 ? (
        <p className="rounded-xl border border-slate-200 bg-white p-6 text-slate-500">{t('audit.empty')}</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs uppercase text-slate-500">
              <tr>
                <th className="px-4 py-3">{t('audit.when')}</th>
                <th className="px-4 py-3">{t('audit.actor')}</th>
                <th className="px-4 py-3">{t('audit.action')}</th>
                <th className="px-4 py-3">{t('audit.record')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {events.map((event) => (
                <tr key={event.id}>
                  <td className="whitespace-nowrap px-4 py-3 text-slate-600">
                    {new Date(event.created_at).toLocaleString()}
                  </td>
                  <td className="px-4 py-3 text-slate-600">{event.actor_user_id ?? 'System'}</td>
                  <td className="px-4 py-3 font-medium text-slate-900">{event.action.replaceAll('_', ' ')}</td>
                  <td className="px-4 py-3 text-slate-600">{event.entity_type} #{event.entity_id}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
