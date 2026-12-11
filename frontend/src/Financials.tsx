import { useEffect, useMemo, useState } from 'react';
import {
  createCharge,
  downloadInvoice,
  getCharges,
  getTenants,
  recordPayment,
  releaseCheckout,
} from './data/api';
import type { ChargeRow, Tenant } from './data/types';
import { Badge, Card, EmptyState, Loading, PageHeader, TableScroll } from './components/ui';
import { money } from './format';
import { useAuthStore } from './authStore';
import { errorMessage } from './auth/authApi';

const FILTERS = ['all', 'overdue', 'pending', 'partial', 'paid'] as const;
type Filter = (typeof FILTERS)[number];
type ManualChargeType = 'rent' | 'prorated_rent' | 'deposit' | 'late_fee' | 'adjustment';

export default function Financials() {
  const canManageTenants = useAuthStore((s) => s.hasPermission('manage_tenants'));
  const [charges, setCharges] = useState<ChargeRow[] | null>(null);
  const [tenants, setTenants] = useState<Tenant[]>([]);
  const [filter, setFilter] = useState<Filter>('overdue');
  const [busy, setBusy] = useState<number | null>(null);
  const [releaseBusy, setReleaseBusy] = useState<number | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState('');
  const currentPeriod = new Date().toISOString().slice(0, 7);
  const [newCharge, setNewCharge] = useState<{
    tenant_id: string;
    amount: string;
    period: string;
    due_date: string;
    charge_type: ManualChargeType;
    description: string;
  }>({
    tenant_id: '',
    amount: '',
    period: currentPeriod,
    due_date: `${currentPeriod}-05`,
    charge_type: 'prorated_rent' as const,
    description: '',
  });

  const load = () => getCharges().then(setCharges).catch(() => setCharges([]));
  useEffect(() => {
    load();
    getTenants().then(setTenants).catch(() => setTenants([]));
  }, []);

  const pay = async (id: number) => {
    setBusy(id);
    try {
      await recordPayment(id, 'cash');
      await load();
    } finally {
      setBusy(null);
    }
  };

  const release = async (id: number) => {
    if (!window.confirm('Confirm you checked WaafiPay and this checkout was not paid.')) return;
    setReleaseBusy(id);
    try {
      await releaseCheckout(id);
      await load();
    } catch (error) {
      setCreateError(errorMessage(error, 'Could not release checkout.'));
    } finally {
      setReleaseBusy(null);
    }
  };

  const submitCharge = async (event: React.FormEvent) => {
    event.preventDefault();
    setCreating(true);
    setCreateError('');
    try {
      await createCharge({
        ...newCharge,
        tenant_id: Number(newCharge.tenant_id),
        amount: Number(newCharge.amount),
      });
      setShowCreate(false);
      setNewCharge({ ...newCharge, amount: '', description: '' });
      await load();
    } catch (error) {
      setCreateError(errorMessage(error, 'Could not create charge.'));
    } finally {
      setCreating(false);
    }
  };

  const rows = useMemo(
    () => (charges ?? []).filter((c) => (filter === 'all' ? true : c.status === filter)),
    [charges, filter],
  );

  const totals = useMemo(() => {
    const list = charges ?? [];
    return {
      overdue: list.filter((c) => c.status === 'overdue').reduce((s, c) => s + c.amount - c.amount_paid, 0),
      pending: list.filter((c) => c.status === 'pending').reduce((s, c) => s + c.amount - c.amount_paid, 0),
      paid: list.reduce((s, c) => s + c.amount_paid, 0),
    };
  }, [charges]);

  if (!charges) return <Loading />;

  return (
    <div className="p-4 sm:p-8 max-w-7xl mx-auto">
      <PageHeader
        title="Rent Roll"
        subtitle="Track monthly charges, follow up on overdue balances, and record payments."
        actions={canManageTenants ? (
          <button
            onClick={() => setShowCreate((value) => !value)}
            className="bg-blue-600 text-white px-4 py-2.5 rounded-xl font-semibold hover:bg-blue-700"
          >
            {showCreate ? 'Cancel' : 'Create charge'}
          </button>
        ) : undefined}
      />

      {showCreate && canManageTenants && (
        <Card className="mb-6 p-5">
          <h2 className="font-bold text-slate-800 mb-4">Create manual charge</h2>
          {createError && <p className="mb-3 text-sm text-red-600">{createError}</p>}
          <form onSubmit={submitCharge} className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <select
              required
              value={newCharge.tenant_id}
              onChange={(event) => setNewCharge({ ...newCharge, tenant_id: event.target.value })}
              className="rounded-xl border border-slate-200 px-3 py-2.5"
            >
              <option value="">Select tenant</option>
              {tenants.map((tenant) => (
                <option key={tenant.id} value={tenant.id}>
                  {tenant.name} — {tenant.unit_label ?? 'Unit'}
                </option>
              ))}
            </select>
            <input
              required
              type="number"
              min="0.01"
              step="0.01"
              placeholder="Amount (USD)"
              value={newCharge.amount}
              onChange={(event) => setNewCharge({ ...newCharge, amount: event.target.value })}
              className="rounded-xl border border-slate-200 px-3 py-2.5"
            />
            <select
              value={newCharge.charge_type}
              onChange={(event) =>
                setNewCharge({
                  ...newCharge,
                  charge_type: event.target.value as ManualChargeType,
                })
              }
              className="rounded-xl border border-slate-200 px-3 py-2.5"
            >
              <option value="prorated_rent">Prorated rent</option>
              <option value="deposit">Deposit</option>
              <option value="late_fee">Late fee</option>
              <option value="adjustment">Adjustment</option>
              <option value="rent">Other rent</option>
            </select>
            <input
              required
              type="month"
              value={newCharge.period}
              onChange={(event) =>
                setNewCharge({
                  ...newCharge,
                  period: event.target.value,
                  due_date: `${event.target.value}-05`,
                })
              }
              className="rounded-xl border border-slate-200 px-3 py-2.5"
            />
            <input
              required
              type="date"
              value={newCharge.due_date}
              onChange={(event) => setNewCharge({ ...newCharge, due_date: event.target.value })}
              className="rounded-xl border border-slate-200 px-3 py-2.5"
            />
            <input
              required
              maxLength={200}
              placeholder="Description"
              value={newCharge.description}
              onChange={(event) => setNewCharge({ ...newCharge, description: event.target.value })}
              className="rounded-xl border border-slate-200 px-3 py-2.5"
            />
            <div className="md:col-span-3">
              <button
                type="submit"
                disabled={creating || tenants.length === 0}
                className="bg-slate-900 text-white px-5 py-2.5 rounded-xl font-semibold disabled:opacity-50"
              >
                {creating ? 'Creating…' : 'Save charge'}
              </button>
            </div>
          </form>
        </Card>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 sm:gap-6 mb-6">
        <Card className="p-5">
          <div className="text-xs font-semibold text-slate-400 uppercase">Overdue</div>
          <div className="text-2xl font-bold text-red-600 mt-1">{money(totals.overdue)}</div>
        </Card>
        <Card className="p-5">
          <div className="text-xs font-semibold text-slate-400 uppercase">Pending</div>
          <div className="text-2xl font-bold text-amber-600 mt-1">{money(totals.pending)}</div>
        </Card>
        <Card className="p-5">
          <div className="text-xs font-semibold text-slate-400 uppercase">Collected</div>
          <div className="text-2xl font-bold text-green-600 mt-1">{money(totals.paid)}</div>
        </Card>
      </div>

      <div className="flex flex-wrap gap-2 mb-4">
        {FILTERS.map((f) => (
          <button
            key={f}
            onClick={() => setFilter(f)}
            className={`px-4 py-2 rounded-xl text-sm font-semibold capitalize transition ${
              filter === f ? 'bg-harmaal-blue text-white' : 'bg-white text-slate-500 border border-slate-200'
            }`}
          >
            {f}
          </button>
        ))}
      </div>

      <Card>
        {rows.length === 0 ? (
          <EmptyState>No {filter === 'all' ? '' : filter} charges.</EmptyState>
        ) : (
          <TableScroll minWidth="min-w-[760px]">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-slate-400 border-b border-slate-100">
                <th className="px-5 py-3 font-semibold">Tenant</th>
                <th className="px-5 py-3 font-semibold">Unit</th>
                <th className="px-5 py-3 font-semibold">Period</th>
                <th className="px-5 py-3 font-semibold">Due</th>
                <th className="px-5 py-3 font-semibold">Amount</th>
                <th className="px-5 py-3 font-semibold">Status</th>
                <th className="px-5 py-3 font-semibold text-right">Action</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((c) => (
                <tr key={c.id} className="border-b border-slate-50 hover:bg-slate-50/50">
                  <td className="px-5 py-3 font-medium text-slate-800">{c.tenant_name}</td>
                  <td className="px-5 py-3 text-slate-500">{c.unit_label}</td>
                  <td className="px-5 py-3 text-slate-500">{c.period}</td>
                  <td className="px-5 py-3 text-slate-500">{c.due_date}</td>
                  <td className="px-5 py-3 font-semibold text-slate-800">
                    {money(c.amount)}
                    {c.amount_paid > 0 && (
                      <div className="text-xs font-normal text-slate-400">Paid {money(c.amount_paid)}</div>
                    )}
                  </td>
                  <td className="px-5 py-3">
                    <Badge value={c.status} />
                  </td>
                  <td className="px-5 py-3">
                    <div className="flex items-center justify-end gap-2">
                      {canManageTenants && c.checkout_pending ? (
                        <button
                          onClick={() => release(c.id)}
                          disabled={releaseBusy === c.id}
                          className="bg-amber-100 text-amber-800 text-xs font-semibold px-3 py-1.5 rounded-lg hover:bg-amber-200 disabled:opacity-50"
                        >
                          {releaseBusy === c.id ? '…' : 'Release checkout'}
                        </button>
                      ) : canManageTenants && c.status !== 'paid' ? (
                        <button
                          onClick={() => pay(c.id)}
                          disabled={busy === c.id}
                          className="bg-blue-600 text-white text-xs font-semibold px-3 py-1.5 rounded-lg hover:bg-blue-700 disabled:opacity-50"
                        >
                          {busy === c.id ? '…' : 'Record payment'}
                        </button>
                      ) : c.status === 'paid' ? (
                        <span className="text-xs text-slate-400">{c.paid_date}</span>
                      ) : null}
                      <button
                        onClick={() => downloadInvoice(c.id)}
                        title="Download PDF to send to the tenant"
                        className="text-xs font-semibold px-3 py-1.5 rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-50"
                      >
                        ⤓ {c.status === 'paid' ? 'Receipt' : c.status === 'overdue' ? 'Reminder' : 'Invoice'}
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </TableScroll>
        )}
      </Card>
    </div>
  );
}
