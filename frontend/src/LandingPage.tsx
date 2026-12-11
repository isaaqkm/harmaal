import type { ReactElement } from 'react';
import { LanguageSwitcher } from './components/LanguageSwitcher';
import { useT } from './i18n';

export default function LandingPage(): ReactElement {
  const t = useT();

  return (
    <div className="min-h-screen-safe overflow-hidden bg-[#FDFBF7] text-[#2A5C82]">
      <header className="absolute left-0 right-0 top-0 z-30 px-6 py-5 sm:px-10 lg:px-12">
        <div className="mx-auto flex max-w-7xl items-center justify-between">
          <a href="/" className="flex items-center gap-3" aria-label="Harmaal home">
            <span className="grid h-10 w-10 place-items-center rounded-xl bg-[#2A5C82] text-lg font-bold text-white shadow-md">H</span>
            <span className="text-xl font-extrabold tracking-tight text-[#2A5C82]">HARMAAL</span>
          </a>
          <LanguageSwitcher />
        </div>
      </header>

      {/* Hero Section */}
      <section className="relative mx-auto flex min-h-[85vh] max-w-7xl items-center px-6 pb-16 pt-28 sm:px-10 lg:px-12 lg:py-20">
        <div className="relative z-10 max-w-2xl">
          <span className="text-[#C5A059] font-bold tracking-widest uppercase text-xs sm:text-sm">
            {t('landing.eyebrow')}
          </span>
          <h1 className="text-4xl sm:text-6xl lg:text-7xl font-extrabold mt-4 mb-6 leading-tight">
            {t('landing.titleLead')} <span className="text-[#A67C52]">Harmaal</span>{' '}
            {t('landing.titleTrail')}
          </h1>
          <p className="text-base sm:text-xl text-slate-600 mb-8 max-w-xl">{t('landing.subtitle')}</p>
          <div className="flex flex-col gap-3 sm:flex-row sm:gap-4">
            <a
              href="/login"
              className="rounded-xl bg-[#2A5C82] px-7 py-3.5 text-center font-bold text-white shadow-lg transition hover:-translate-y-0.5 hover:bg-[#234C6B]"
            >
              {t('landing.ctaManagement')}
            </a>
            <a
              href="/tenant-login"
              className="rounded-xl border border-[#A67C52]/30 bg-white px-7 py-3.5 text-center font-bold text-[#A67C52] shadow-sm transition hover:-translate-y-0.5 hover:bg-[#A67C52] hover:text-white"
            >
              {t('landing.ctaTenant')}
            </a>
          </div>
        </div>
        <div className="absolute right-0 hidden w-[44%] translate-x-6 lg:block" aria-hidden="true">
          <div className="relative rounded-[2rem] border border-white/70 bg-white/70 p-4 shadow-2xl shadow-slate-300/40 backdrop-blur">
            <div className="rounded-[1.35rem] bg-[#F7F4ED] p-5">
              <div className="mb-5 flex items-center justify-between">
                <div>
                  <div className="text-xs font-bold uppercase tracking-widest text-slate-400">Portfolio</div>
                  <div className="mt-1 text-lg font-bold text-slate-900">Revenue overview</div>
                </div>
                <div className="h-9 w-9 rounded-full bg-[#C5A059]/20" />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div className="rounded-2xl bg-white p-4 shadow-sm">
                  <div className="text-xs text-slate-400">Collected</div>
                  <div className="mt-2 text-xl font-bold text-[#2A5C82]">$24.8K</div>
                </div>
                <div className="rounded-2xl bg-[#2A5C82] p-4 text-white shadow-sm">
                  <div className="text-xs text-white/60">Occupancy</div>
                  <div className="mt-2 text-xl font-bold">94%</div>
                </div>
              </div>
              <div className="mt-3 grid grid-cols-7 items-end gap-2 rounded-2xl bg-white p-4 pt-6">
                {[38, 52, 47, 68, 58, 82, 76].map((height, index) => (
                  <div
                    key={index}
                    className="rounded-t-md bg-[#C5A059]/80"
                    style={{ height: `${height}px` }}
                  />
                ))}
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Philosophy Section */}
      <section className="py-16 sm:py-24 px-6 sm:px-10 lg:px-12 bg-white">
        <h2 className="text-2xl sm:text-4xl font-bold text-center mb-10 sm:mb-16">
          {t('landing.philosophyTitle')}
        </h2>
        <div className="grid grid-cols-1 gap-10 sm:gap-12 text-center md:grid-cols-3">
          <div>
            <div className="text-4xl mb-4">🏠</div>
            <h3 className="text-xl font-bold mb-2">{t('landing.card1Title')}</h3>
            <p className="text-slate-500">{t('landing.card1Body')}</p>
          </div>
          <div>
            <div className="text-4xl mb-4">🛡️</div>
            <h3 className="text-xl font-bold mb-2">{t('landing.card2Title')}</h3>
            <p className="text-slate-500">{t('landing.card2Body')}</p>
          </div>
          <div>
            <div className="text-4xl mb-4">📈</div>
            <h3 className="text-xl font-bold mb-2">{t('landing.card3Title')}</h3>
            <p className="text-slate-500">{t('landing.card3Body')}</p>
          </div>
        </div>
      </section>
    </div>
  );
}
