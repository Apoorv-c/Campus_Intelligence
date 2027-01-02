"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { api } from "../../../lib/api";
import { formatPaise } from "../../../lib/roles";
import {
  CollectionReport,
  FunnelReport,
  errorText,
  shortDateTime,
} from "../../../lib/overview";

export default function ReportsPage() {
  const [funnel, setFunnel] = useState<FunnelReport | null>(null);
  const [floatError, setFloatError] = useState<string | null>(null);
  const [collection, setCollection] = useState<CollectionReport | null>(null);
  const [collectionError, setCollectionError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const loadFunnel = useCallback(async () => {
    setFloatError(null);
    try {
      setFunnel(await api<FunnelReport>("/reports/admissions-funnel"));
    } catch (err) {
      setFloatError(errorText(err, "Cannot load the admissions funnel."));
    }
  }, []);

  const loadCollection = useCallback(async () => {
    setCollectionError(null);
    try {
      setCollection(await api<CollectionReport>("/reports/collection"));
    } catch (err) {
      setCollectionError(errorText(err, "Cannot load the fee collection report."));
    }
  }, []);

  useEffect(() => {
    void loadFunnel();
    void loadCollection();
  }, [loadFunnel, loadCollection, reloadKey]);

  return (
    <section className="space-y-6">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Reports</h1>
          <p className="mt-1 text-sm text-slate-600">
            Admissions funnel and fee collection. Money is shown in whole rupees; the CSV files keep paise.
          </p>
        </div>
        <div className="flex flex-wrap gap-2 text-sm">
          <button
            onClick={() => setReloadKey((k) => k + 1)}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50"
          >
            Refresh
          </button>
          <Link
            href="/overview"
            className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50"
          >
            Overview
          </Link>
        </div>
      </header>

      <section className="rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-slate-900">Admissions funnel</h2>
            <p className="text-xs text-slate-500">
              Enquiry → submitted → recommended → offered → accepted → enrolled.
            </p>
          </div>
          <a
            href="/api/v1/reports/admissions-funnel.csv"
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50"
          >
            Export CSV
          </a>
        </div>

        {floatError && (
          <p role="alert" className="mt-3 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
            {floatError}
          </p>
        )}
        {!funnel && !floatError && <p className="mt-3 text-sm text-slate-600">Loading the admissions funnel...</p>}

        {funnel && (
          <>
            {funnel.funnel.every((step) => step.count === 0) ? (
              <p className="mt-3 text-sm text-slate-600">
                No enquiries or applications yet. Start on the Admissions Desk.
              </p>
            ) : (
              <div className="mt-3 overflow-x-auto">
                <table className="w-full min-w-[560px] text-left text-sm">
                  <thead className="text-xs uppercase text-slate-500">
                    <tr>
                      <th className="py-1 pr-3">Step</th>
                      <th className="py-1 pr-3">Count</th>
                      <th className="py-1 pr-3">From previous step</th>
                      <th className="py-1">From enquiries</th>
                    </tr>
                  </thead>
                  <tbody>
                    {funnel.funnel.map((step) => (
                      <tr key={step.key} className="border-t border-slate-100">
                        <td className="py-1.5 pr-3 text-slate-900">{step.label}</td>
                        <td className="py-1.5 pr-3 font-semibold text-slate-900">{step.count}</td>
                        <td className="py-1.5 pr-3 text-slate-700">
                          {step.from_previous_percent === null ? "—" : `${step.from_previous_percent}%`}
                        </td>
                        <td className="py-1.5 text-slate-700">
                          {step.from_enquiries_percent === null ? "—" : `${step.from_enquiries_percent}%`}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <h3 className="mt-5 text-sm font-semibold text-slate-900">By programme</h3>
            {funnel.by_programme.length === 0 ? (
              <p className="mt-2 text-sm text-slate-600">No application yet.</p>
            ) : (
              <div className="mt-2 overflow-x-auto">
                <table className="w-full min-w-[720px] text-left text-sm">
                  <thead className="text-xs uppercase text-slate-500">
                    <tr>
                      <th className="py-1 pr-3">Programme</th>
                      <th className="py-1 pr-3">Applications</th>
                      <th className="py-1 pr-3">Submitted</th>
                      <th className="py-1 pr-3">Recommended</th>
                      <th className="py-1 pr-3">Offered</th>
                      <th className="py-1 pr-3">Accepted</th>
                      <th className="py-1">Enrolled</th>
                    </tr>
                  </thead>
                  <tbody>
                    {funnel.by_programme.map((row) => (
                      <tr key={row.programme_id} className="border-t border-slate-100">
                        <td className="py-1.5 pr-3 text-slate-900">
                          {row.code} · {row.name}
                        </td>
                        <td className="py-1.5 pr-3">{row.total}</td>
                        <td className="py-1.5 pr-3">{row.submitted}</td>
                        <td className="py-1.5 pr-3">{row.recommended}</td>
                        <td className="py-1.5 pr-3">{row.offered}</td>
                        <td className="py-1.5 pr-3">{row.accepted}</td>
                        <td className="py-1.5 font-semibold">{row.enrolled}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <p className="mt-3 text-xs text-slate-500">
              Enquiries: {funnel.enquiries.total} in total, {funnel.enquiries.converted} converted. Applications in
              the list: {funnel.applications_total}. Made {shortDateTime(funnel.generated_at)}.
            </p>
          </>
        )}
      </section>

      <section className="rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-slate-900">Fee collection</h2>
            <p className="text-xs text-slate-500">
              Demand, collected (active instalment allocations), waivers and what is still due.
            </p>
          </div>
          <a
            href="/api/v1/reports/collection.csv"
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50"
          >
            Export CSV
          </a>
        </div>

        {collectionError && (
          <p role="alert" className="mt-3 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
            {collectionError}
          </p>
        )}
        {!collection && !collectionError && (
          <p className="mt-3 text-sm text-slate-600">Loading the fee collection report...</p>
        )}

        {collection && (
          <>
            {collection.summary.active_plans === 0 ? (
              <p className="mt-3 text-sm text-slate-600">
                No active fee plan yet. A fee plan starts when the registrar approves an admission.
              </p>
            ) : (
              <>
                <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
                  <div className="rounded-lg border border-slate-200 p-3">
                    <p className="text-xs text-slate-500">Demand</p>
                    <p className="text-lg font-semibold text-slate-900">
                      {formatPaise(collection.summary.demand_paise)}
                    </p>
                  </div>
                  <div className="rounded-lg border border-slate-200 p-3">
                    <p className="text-xs text-slate-500">Collected</p>
                    <p className="text-lg font-semibold text-emerald-800">
                      {formatPaise(collection.summary.collected_paise)}
                    </p>
                  </div>
                  <div className="rounded-lg border border-slate-200 p-3">
                    <p className="text-xs text-slate-500">Outstanding</p>
                    <p className="text-lg font-semibold text-amber-800">
                      {formatPaise(collection.summary.outstanding_paise)}
                    </p>
                  </div>
                  <div className="rounded-lg border border-slate-200 p-3">
                    <p className="text-xs text-slate-500">Waived</p>
                    <p className="text-lg font-semibold text-slate-900">
                      {formatPaise(collection.summary.waived_paise)}
                    </p>
                  </div>
                  <div className="rounded-lg border border-slate-200 p-3">
                    <p className="text-xs text-slate-500">Credit balance</p>
                    <p className="text-lg font-semibold text-slate-900">
                      {formatPaise(collection.summary.credit_paise)}
                    </p>
                  </div>
                  <div className="rounded-lg border border-slate-200 p-3">
                    <p className="text-xs text-slate-500">Refunded</p>
                    <p className="text-lg font-semibold text-slate-900">
                      {formatPaise(collection.summary.refunded_paise)}
                    </p>
                  </div>
                  <div className="rounded-lg border border-slate-200 p-3">
                    <p className="text-xs text-slate-500">Collection</p>
                    <p className="text-lg font-semibold text-slate-900">
                      {collection.summary.collection_percent}%
                    </p>
                  </div>
                </div>

                <h3 className="mt-5 text-sm font-semibold text-slate-900">By programme</h3>
                <div className="mt-2 overflow-x-auto">
                  <table className="w-full min-w-[640px] text-left text-sm">
                    <thead className="text-xs uppercase text-slate-500">
                      <tr>
                        <th className="py-1 pr-3">Programme</th>
                        <th className="py-1 pr-3">Students</th>
                        <th className="py-1 pr-3">Demand</th>
                        <th className="py-1 pr-3">Collected</th>
                        <th className="py-1 pr-3">Waived</th>
                        <th className="py-1">Outstanding</th>
                      </tr>
                    </thead>
                    <tbody>
                      {collection.by_programme.map((row) => (
                        <tr key={row.code} className="border-t border-slate-100">
                          <td className="py-1.5 pr-3 text-slate-900">
                            {row.code} · {row.name}
                          </td>
                          <td className="py-1.5 pr-3">{row.students}</td>
                          <td className="py-1.5 pr-3">{formatPaise(row.demand_paise)}</td>
                          <td className="py-1.5 pr-3">{formatPaise(row.collected_paise)}</td>
                          <td className="py-1.5 pr-3">{formatPaise(row.waived_paise ?? 0)}</td>
                          <td className="py-1.5 font-semibold">{formatPaise(row.outstanding_paise)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <h3 className="mt-5 text-sm font-semibold text-slate-900">By instalment</h3>
                <div className="mt-2 overflow-x-auto">
                  <table className="w-full min-w-[640px] text-left text-sm">
                    <thead className="text-xs uppercase text-slate-500">
                      <tr>
                        <th className="py-1 pr-3">Instalment</th>
                        <th className="py-1 pr-3">Plans</th>
                        <th className="py-1 pr-3">Demand</th>
                        <th className="py-1 pr-3">Collected</th>
                        <th className="py-1">Outstanding</th>
                      </tr>
                    </thead>
                    <tbody>
                      {collection.by_instalment.map((row) => (
                        <tr key={row.sequence} className="border-t border-slate-100">
                          <td className="py-1.5 pr-3 text-slate-900">
                            {row.sequence} · {row.label}
                          </td>
                          <td className="py-1.5 pr-3">{row.plans}</td>
                          <td className="py-1.5 pr-3">{formatPaise(row.demand_paise)}</td>
                          <td className="py-1.5 pr-3">{formatPaise(row.collected_paise)}</td>
                          <td className="py-1.5 font-semibold">{formatPaise(row.outstanding_paise)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <h3 className="mt-5 text-sm font-semibold text-slate-900">Collected by month</h3>
                {collection.by_month.length === 0 ? (
                  <p className="mt-2 text-sm text-slate-600">No receipt yet.</p>
                ) : (
                  <div className="mt-2 overflow-x-auto">
                    <table className="w-full min-w-[420px] text-left text-sm">
                      <thead className="text-xs uppercase text-slate-500">
                        <tr>
                          <th className="py-1 pr-3">Month</th>
                          <th className="py-1 pr-3">Receipts</th>
                          <th className="py-1">Collected</th>
                        </tr>
                      </thead>
                      <tbody>
                        {collection.by_month.map((row) => (
                          <tr key={row.month} className="border-t border-slate-100">
                            <td className="py-1.5 pr-3 text-slate-900">{row.month}</td>
                            <td className="py-1.5 pr-3">{row.receipts}</td>
                            <td className="py-1.5 font-semibold">{formatPaise(row.collected_paise)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </>
            )}
            <p className="mt-3 text-xs text-slate-500">Made {shortDateTime(collection.generated_at)}.</p>
          </>
        )}
      </section>
    </section>
  );
}
