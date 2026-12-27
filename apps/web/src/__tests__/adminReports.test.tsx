import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import type { ReportRead } from "@twin/contracts";

import { ReportsView } from "@/admin/ReportsView";
import { api, ApiError } from "@/api/client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function renderView() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ReportsView />
    </QueryClientProvider>,
  );
}

const place = "2a1f0c9e-0000-4000-8000-000000000009";
const rows: ReportRead[] = [
  {
    id: "2a1f0c9e-0000-4000-8000-000000000002",
    createdAt: "2026-12-27T07:05:00Z",
    place,
    reason: "My house is in it",
    email: "ada@example.com",
  },
  {
    id: "2a1f0c9e-0000-4000-8000-000000000001",
    createdAt: "2026-12-27T06:05:00Z",
    place: "javascript:alert(1)",
    reason: "Broken",
    email: null,
  },
];

it("lists the reports, linking only a place id and an email", async () => {
  vi.spyOn(api, "GET").mockResolvedValue({ data: rows, response: new Response() });
  renderView();
  const [first, second] = within(await screen.findByTestId("reports-table")).getAllByTestId(
    "report-row",
  );
  expect(within(first!).getByRole("link", { name: place })).toHaveAttribute(
    "href",
    `/scene.html#${place}`,
  );
  expect(within(first!).getByRole("link", { name: "ada@example.com" })).toHaveAttribute(
    "href",
    "mailto:ada@example.com",
  );
  expect(second).toHaveTextContent("Broken");
  expect(within(second!).queryByRole("link")).toBeNull();
});

it("asks for the write token when the API refuses without it", async () => {
  vi.spyOn(api, "GET").mockRejectedValue(
    new ApiError(401, { title: "Unauthorized", status: 401 }, "Unauthorized"),
  );
  renderView();
  expect(await screen.findByRole("alert")).toHaveTextContent("Enter the write token");
});
