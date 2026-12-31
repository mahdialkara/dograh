import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import WorkspacePage from "./page";

const { auth, access, listMembers, listRoles, workspaceProfile, createMember, resetPassword, changeRole } = vi.hoisted(() => ({
    auth: { user: { id: 1 }, loading: false, redirectToLogin: vi.fn() },
    access: {
        ready: true, loading: false, refresh: vi.fn(),
        access: { workspace: { id: 12, name: "Support", role: "owner" } } as { workspace: { id: number; name: string; role: string } } | null,
        can: vi.fn<(permission: string) => boolean>(),
        hasFeature: vi.fn<(feature: string) => boolean>(),
    },
    listMembers: vi.fn(),
    listRoles: vi.fn(),
    workspaceProfile: vi.fn(),
    createMember: vi.fn(),
    resetPassword: vi.fn(),
    changeRole: vi.fn(),
}));

vi.mock("@/lib/auth", () => ({ useAuth: () => auth }));
vi.mock("@/lib/browserReload", () => ({ restartApp: vi.fn(), reloadApp: vi.fn() }));
vi.mock("@/context/AccessContext", () => ({ useAccess: () => access }));
vi.mock("@/client/sdk.gen", () => ({
    listMembersApiV1OrganizationsMembersGet: listMembers,
    listRolesApiV1OrganizationsRolesGet: listRoles,
    getWorkspaceProfileApiV1OrganizationsCurrentGet: workspaceProfile,
    createMemberApiV1OrganizationsMembersPost: createMember,
    resetMemberPasswordApiV1OrganizationsMembersUserIdPasswordPut: resetPassword,
    changeMemberRoleApiV1OrganizationsMembersUserIdPatch: changeRole,
    removeMemberApiV1OrganizationsMembersUserIdDelete: vi.fn(),
    leaveWorkspaceApiV1OrganizationsLeavePost: vi.fn(),
    updateWorkspaceProfileApiV1OrganizationsCurrentPatch: vi.fn(),
    deleteWorkspaceApiV1OrganizationsCurrentDelete: vi.fn(),
}));

const ROLES = [
    { role: "owner", description: "", permissions: [], assignable: false },
    { role: "admin", description: "", permissions: [], assignable: true },
    { role: "viewer", description: "", permissions: [], assignable: true },
];

function asManager(manager: boolean) {
    access.can.mockImplementation(permission => permission === "members.read" || (manager && permission === "members.manage"));
    access.hasFeature.mockImplementation(feature => manager && ["member_invites", "role_assignment"].includes(feature));
}

beforeEach(() => {
    vi.clearAllMocks();
    listRoles.mockResolvedValue({ data: ROLES });
    listMembers.mockResolvedValue({ data: { members: [] } });
    workspaceProfile.mockResolvedValue({ data: { default_member_role: "admin" } });
});

it("lets an admin create an account and reloads the member list", async () => {
    asManager(true);
    createMember.mockResolvedValue({ data: { user_id: 5, email: "kim@example.com", role: "admin", account_created: true } });
    render(<WorkspacePage />);
    await screen.findByText(/0 people have access/);

    fireEvent.change(screen.getByLabelText("Work email"), { target: { value: "kim@example.com" } });
    fireEvent.change(screen.getByLabelText("Starting password"), { target: { value: "start-pass-123" } });
    fireEvent.click(screen.getByRole("button", { name: "Add member" }));

    await waitFor(() => expect(createMember).toHaveBeenCalledOnce());
    // The role was not chosen by hand, so the workspace default applies.
    expect(createMember).toHaveBeenCalledWith({
        body: { email: "kim@example.com", name: null, password: "start-pass-123", role: "admin" },
    });
    await waitFor(() => expect(listMembers).toHaveBeenCalledTimes(2));
});

it("tells the admin why an account could not be created", async () => {
    asManager(true);
    createMember.mockResolvedValue({ error: { detail: "This person is already a member." } });
    render(<WorkspacePage />);
    await screen.findByText(/0 people have access/);

    fireEvent.change(screen.getByLabelText("Work email"), { target: { value: "kim@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Add member" }));

    expect((await screen.findByRole("alert")).textContent).toBe("This person is already a member.");
});

it("does not offer account creation to someone who cannot manage members", async () => {
    asManager(false);
    render(<WorkspacePage />);
    await screen.findByText(/0 people have access/);

    expect(screen.queryByLabelText("Work email")).toBeNull();
    expect(screen.queryByRole("button", { name: "Add member" })).toBeNull();
});

it("never offers the owner role on the add-member form", async () => {
    asManager(true);
    render(<WorkspacePage />);
    await screen.findByLabelText("Work email");
    // The workspace default here is a grantable role; owner is absent from the list of choices.
    expect(screen.getByRole("combobox", { name: "Role" }).textContent).toBe("Admin");
});

it("lets an admin set a member's password from the member list", async () => {
    asManager(true);
    listMembers.mockResolvedValue({
        data: { members: [{ user_id: 5, email: "kim@example.com", role: "admin", is_you: false }] },
    });
    resetPassword.mockResolvedValue({ data: undefined });
    render(<WorkspacePage />);
    await screen.findByText("kim@example.com");

    fireEvent.click(screen.getByRole("button", { name: "Set password for kim@example.com" }));
    fireEvent.change(screen.getByLabelText("New password"), { target: { value: "a-new-pass-123" } });
    fireEvent.click(screen.getByRole("button", { name: "Set password" }));

    await waitFor(() => expect(resetPassword).toHaveBeenCalledWith({ path: { user_id: 5 }, body: { password: "a-new-pass-123" } }));
});

it("sends a role change to the API and reports the API's answer", async () => {
    const { changeMemberRoleApiV1OrganizationsMembersUserIdPatch } = await import("@/client/sdk.gen");
    const { changeMemberRole } = await import("@/ee");

    vi.mocked(changeMemberRoleApiV1OrganizationsMembersUserIdPatch).mockResolvedValueOnce({ data: undefined } as never);
    expect(await changeMemberRole(5, "viewer")).toEqual({});
    expect(changeMemberRoleApiV1OrganizationsMembersUserIdPatch).toHaveBeenLastCalledWith({ path: { user_id: 5 }, body: { role: "viewer" } });

    vi.mocked(changeMemberRoleApiV1OrganizationsMembersUserIdPatch).mockResolvedValueOnce({ error: { detail: "Nope." } } as never);
    expect(await changeMemberRole(5, "admin")).toEqual({ error: { detail: "Nope." } });
});
