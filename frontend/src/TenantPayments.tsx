import { useEffect, useState } from 'react';
import { downloadMyInvoice, getMyCharges, getPaymentAvailability, startChargeCheckout } from './data/api';
import type { Charge } from './data/types';
import { Badge, Card, EmptyState, Loading, PageHeader, TableScroll } from './components/ui';
import { money } from './format';

export default function TenantPayments() {
  const [charges, setCharges] = useState<Charge[] | null>(null);
  const [onlinePaymentsAvailable, setOnlinePaymentsAvailable] = useState(false);
  const [startingChargeId, setStartingChargeId] = useState<number | null>(null);
  const [checkoutError, setCheckoutError] = useState<string | null>(null);
  const [checkoutChargeId] = useState(() => {
    const rawId = new URLSearchParams(window.location.search).get('charge_id');
    const parsedId = rawId ? Number(rawId) : NaN;
    return Number.isInteger(parsedId) && parsedId > 0 ? parsedId : null;
  });
  const [checkoutNotice, setCheckoutNotice] = useState(() =>
    new URLSearchParams(window.location.search).get('checkout') === 'processing',
  );

  useEffect(() => {
    getMyCharges().then(setCharges).catch(() => setCharges([]));
    getPaymentAvailability()
      .then(({ available }) => setOnlinePaymentsAvailable(available))
      .catch(() => setOnlinePaymentsAvailable(false));
  }, []);

  useEffect(() => {
    if (!checkoutNotice) return;
    let checks = 0;
    const timer = window.setInterval(() => {
      checks += 1;
      getMyCharges()
        .then((latest) => {
          setCharges(latest);
          if (latest.some((charge) => charge.id === checkoutChargeId && charge.status === 'paid') || checks >= 5) {
            window.clearInterval(timer);
            setCheckoutNotice(false);
          }
        })
        .catch(() => {
          if (checks >= 5) {
            window.clearInterval(timer);
            setCheckoutNotice(false);
          }
        });
    }, 3000);
    return () => window.clearInterval(timer);
  }, [checkoutChargeId, checkoutNotice]);

  async function beginCheckout(chargeId: number) {
    setStartingChargeId(chargeId);
    setCheckoutError(null);
    try {
      const checkout = await startChargeCheckout(chargeId);
      window.location.assign(checkout.checkout_url);
    } catch {
      setCheckoutError('Could not start checkout. Please try again or contact your property manager.');
      setStartingChargeId(null);
    }
  }

  if (!charges) return <Loading />;

  return (
    <div className="p-4 sm:p-8 max-w-3xl mx-auto">
      <PageHeader title="Payments" subtitle="Your monthly rent ledger." />
      {checkoutNotice && (
        <p className="mb-4 rounded-lg bg-blue-50 px-4 py-3 text-sm text-blue-800">
          Checking for a verified payment confirmation. Your balance changes only after confirmation from the payment provider.
        </p>
      )}
      {checkoutError && (
        <p role="alert" className="mb-4 rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700">
          {checkoutError}
        </p>
      )}
      <Card>
        {charges.length === 0 ? (
          <EmptyState>No charges on file.</EmptyState>
        ) : (
          <TableScroll minWidth="min-w-[680px]">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-slate-400 border-b border-slate-100">
                <th className="px-5 py-3 font-semibold">Period</th>
                <th className="px-5 py-3 font-semibold">Due</th>
                <th className="px-5 py-3 font-semibold">Amount</th>
                <th className="px-5 py-3 font-semibold">Status</th>
                <th className="px-5 py-3 font-semibold">Paid</th>
                <th className="px-5 py-3 font-semibold text-right">Invoice</th>
              </tr>
            </thead>
            <tbody>
              {charges.map((c) => (
                <tr key={c.id} className="border-b border-slate-50">
                  <td className="px-5 py-3 font-medium text-slate-800">{c.period}</td>
                  <td className="px-5 py-3 text-slate-500">{c.due_date}</td>
                  <td className="px-5 py-3 font-semibold text-slate-800">{money(c.amount)}</td>
                  <td className="px-5 py-3">
                    <Badge value={c.status} />
                  </td>
                  <td className="px-5 py-3 text-slate-500">{c.paid_date ?? '—'}</td>
                  <td className="px-5 py-3 text-right">
                    <div className="flex justify-end gap-2">
                      {onlinePaymentsAvailable && c.status !== 'paid' && (
                        <button
                          onClick={() => beginCheckout(c.id)}
                          disabled={startingChargeId === c.id}
                          className="text-xs font-semibold px-3 py-1.5 rounded-lg bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-50"
                        >
                          {startingChargeId === c.id ? 'Starting…' : 'Pay online (USD)'}
                        </button>
                      )}
                      <button
                        onClick={() => downloadMyInvoice(c.id)}
                        className="text-xs font-semibold px-3 py-1.5 rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-50"
                      >
                        ⤓ {c.status === 'paid' ? 'Receipt' : 'Invoice'}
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
      <p className="text-xs text-slate-400 mt-4">
        Online checkout is available when enabled by management. Payments are recorded after verified provider confirmation. Questions about a charge? Contact your property manager.
      </p>
    </div>
  );
}
