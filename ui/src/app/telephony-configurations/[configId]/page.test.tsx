import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { expect, it, vi } from "vitest";

import TelephonyConfigurationDetailPage from "./page";

const mocks = vi.hoisted(() => ({
  auth: { user: { id: 1 }, loading: false, getAccessToken: vi.fn() },
  can: vi.fn(),
  config: vi.fn(),
  numbers: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useParams: () => ({ configId: "70" }),
  useRouter: () => ({}),
}));
vi.mock("@/lib/auth", () => ({ useAuth: () => mocks.auth }));
vi.mock("@/context/AccessContext", () => ({ useAccess: () => ({ can: mocks.can }) }));
vi.mock("@/context/AppConfigContext", () => ({ useAppConfig: () => ({}) }));
vi.mock("@/context/OrgConfigContext", () => ({ useOrgConfig: () => ({}) }));
vi.mock("@/hooks/useOrganizationTimezone", () => ({ useOrganizationTimezone: () => "UTC" }));
vi.mock("@/components/layout/PageShell", () => ({
  PageShell: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
vi.mock("@/components/telephony/ConfigFormDialog", () => ({ ConfigFormDialog: () => null }));
vi.mock("@/components/telephony/PhoneNumberDialog", () => ({ PhoneNumberDialog: () => null }));
vi.mock("@/client/sdk.gen", () => ({
  getTelephonyConfigurationByIdApiV1OrganizationsTelephonyConfigsConfigIdGet: mocks.config,
  listPhoneNumbersApiV1OrganizationsTelephonyConfigsConfigIdPhoneNumbersGet: mocks.numbers,
}));

it.each([false, true])("shows trunk and number actions only to managers (manage=%s)", async (manage) => {
  mocks.can.mockImplementation((permission: string) => manage && permission === "telephony.manage");
  mocks.config.mockResolvedValue({
    data: {
      id: 70,
      name: "Phone service",
      provider: "cloudonix",
      updated_at: "2026-01-01T00:00:00Z",
      supports_trunks: true,
      trunks: [{ id: 7, name: "india-carrier", enabled: true }],
    },
  });
  mocks.numbers.mockResolvedValue({
    data: {
      phone_numbers: [{
        id: 4, address: "+919000000001", address_type: "pstn", telephony_trunk_id: 7,
      }],
    },
  });
  render(<TelephonyConfigurationDetailPage />);
  await screen.findByText("Outbound trunks");
  expect(screen.getAllByText("+919000000001")).toHaveLength(2);
  for (const name of [
    "Add trunk", "Add number", "Edit trunk india-carrier", "Delete trunk india-carrier",
    "Edit +919000000001",
  ]) {
    expect(Boolean(screen.queryByRole("button", { name })), name).toBe(manage);
  }
});
