/** Reports: problems with a place, sent by anyone from the /report page, newest first. */
import { EmptyState, Spinner } from "@twin/ui";

import { ApiError } from "@/api/client";

import { formatDate, mailtoHref } from "./format";
import { useReports } from "./queries";

const PLACE_ID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

export function ReportsView() {
  const reports = useReports();

  if (reports.isPending) return <Spinner />;
  if (reports.isError) {
    const needsToken = reports.error instanceof ApiError && reports.error.status === 401;
    return (
      <p className="admin-error" role="alert">
        {needsToken ? "Enter the write token to see reports." : "Could not load reports."}
      </p>
    );
  }

  const rows = reports.data;
  return (
    <section className="admin-card" aria-labelledby="reports-heading">
      <div className="admin-card__head">
        <h2 id="reports-heading">Reports</h2>
      </div>

      {rows.length === 0 ? (
        <EmptyState title="No reports" />
      ) : (
        <table className="admin-table" data-testid="reports-table">
          <caption className="sr-only">Reports about places, newest first</caption>
          <thead>
            <tr>
              <th scope="col">Received</th>
              <th scope="col">Place</th>
              <th scope="col">Reason</th>
              <th scope="col">Email</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const mailto = row.email ? mailtoHref(row.email) : null;
              return (
                <tr key={row.id} data-testid="report-row">
                  <td className="admin-num">{formatDate(row.createdAt)}</td>
                  <td>
                    {PLACE_ID.test(row.place) ? (
                      <a href={`/scene.html#${row.place}`}>{row.place}</a>
                    ) : (
                      row.place || "—"
                    )}
                  </td>
                  <td className="admin-notes">{row.reason}</td>
                  <td>{mailto ? <a href={mailto}>{row.email}</a> : (row.email ?? "—")}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}
