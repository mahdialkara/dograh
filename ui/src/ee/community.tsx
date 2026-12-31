"use client";

import { RefreshCw } from "lucide-react";
import { type FC, type FormEvent, type ReactNode, useEffect, useState } from "react";
import { toast } from "sonner";

import {
    changeMemberRoleApiV1OrganizationsMembersUserIdPatch,
    createMemberApiV1OrganizationsMembersPost,
    getWorkspaceProfileApiV1OrganizationsCurrentGet,
    resetMemberPasswordApiV1OrganizationsMembersUserIdPasswordPut,
} from "@/client/sdk.gen";
import type { RoleInfo } from "@/client/types.gen";
import { PageSection } from "@/components/layout/PageLayout";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from "@/components/ui/select";
import { roleLabel } from "@/lib/access/permissions";
import { detailFromError } from "@/lib/apiError";

export function EnterpriseNotice({ children }: { children: ReactNode }) {
    // Accounts and roles are built into every edition; nothing here is upsold.
    return <>{children}</>;
}

// No 0/O/1/l/I, so a password read out loud or retyped is unambiguous.
const PASSWORD_ALPHABET = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789";

/** A random starting password, for the admin to share with the new member. */
export function generatePassword(length = 16): string {
    const values = crypto.getRandomValues(new Uint32Array(length));
    return Array.from(values, (value) => PASSWORD_ALPHABET[value % PASSWORD_ALPHABET.length]).join("");
}

type AddMemberSectionProps = {
    roles: RoleInfo[] | null;
    /** Called after someone was added, so the member list can be reloaded. */
    onAdded?: () => Promise<void> | void;
};

/**
 * Give someone access to this workspace. This app owns sign-in, so an admin
 * creates the account here and shares its password with the person. There is
 * no invitation link and no open sign-up.
 */
export const InvitationsSection: FC<AddMemberSectionProps> = ({ roles, onAdded }) => {
    // Only roles this admin may hand out; the owner role is transferred, never granted here.
    const assignable = roles?.filter((role) => role.assignable && role.role !== "owner") ?? [];
    const [name, setName] = useState("");
    const [email, setEmail] = useState("");
    const [password, setPassword] = useState("");
    const [showPassword, setShowPassword] = useState(false);
    const [role, setRole] = useState("");
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState<string | null>(null);

    // Start on the workspace's default member role.
    useEffect(() => {
        let active = true;
        getWorkspaceProfileApiV1OrganizationsCurrentGet()
            .then((res) => { if (active && !res.error && res.data) setRole(res.data.default_member_role); })
            .catch(() => undefined);
        return () => { active = false; };
    }, []);

    const chosenRole = assignable.some((item) => item.role === role) ? role : assignable[0]?.role ?? "";

    const submit = async (e: FormEvent) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        const res = await createMemberApiV1OrganizationsMembersPost({
            body: {
                email: email.trim(),
                name: name.trim() || null,
                password: password || null,
                role: chosenRole || null,
            },
        }).catch(() => null);
        setBusy(false);
        if (!res || res.error) {
            setError(detailFromError(res?.error, "Could not add this person"));
            return;
        }
        const who = res.data?.email ?? email.trim();
        toast.success(res.data?.account_created ? `Account created for ${who}` : `${who} added to this workspace`);
        if (password) {
            // The admin has not shared it yet; a reset clears it.
            toast.info("Share the email and password with them. They sign in as usual.");
        }
        setName("");
        setEmail("");
        setPassword("");
        await onAdded?.();
    };

    return <PageSection title="Add a member" description="Create an account for someone, or add an email that already has one. Only people listed below can sign in to this workspace.">
        <form onSubmit={submit} className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-2">
                <Label htmlFor="member-name">Name</Label>
                <Input id="member-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} autoComplete="off" />
            </div>
            <div className="space-y-2">
                <Label htmlFor="member-email">Work email</Label>
                <Input id="member-email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} maxLength={254} autoComplete="off" placeholder="name@company.com" />
            </div>
            <div className="space-y-2">
                <Label htmlFor="member-password">Starting password</Label>
                <div className="flex gap-2">
                    <Input id="member-password" type={showPassword ? "text" : "password"} value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" placeholder="At least 8 characters" aria-describedby="member-password-hint" />
                    <Button type="button" variant="outline" onClick={() => { const next = generatePassword(); setPassword(next); setShowPassword(true); }}>
                        <RefreshCw className="size-4" />Generate
                    </Button>
                </div>
                <p id="member-password-hint" className="text-xs text-muted-foreground">
                    For a new account. Leave it empty if the email already has an account.
                </p>
            </div>
            <div className="space-y-2">
                <Label htmlFor="member-role">Role</Label>
                <Select value={chosenRole} onValueChange={setRole}>
                    <SelectTrigger id="member-role" className="w-full">
                        <SelectValue placeholder="Choose a role" />
                    </SelectTrigger>
                    <SelectContent>
                        {assignable.map((item) => <SelectItem key={item.role} value={item.role}>{roleLabel(item.role)}</SelectItem>)}
                    </SelectContent>
                </Select>
            </div>
            {error && <p role="alert" className="text-sm text-destructive sm:col-span-2">{error}</p>}
            <div className="sm:col-span-2">
                <Button type="submit" disabled={busy || !email.trim() || !chosenRole}>
                    {busy ? "Adding…" : "Add member"}
                </Button>
            </div>
        </form>
    </PageSection>;
};

export const AcceptInvitation: FC<{ token: string }> = () => (
    <div className="space-y-2 text-center">
        <h1 className="text-2xl font-semibold tracking-tight">Workspace invitation</h1>
        <p className="text-sm leading-6 text-muted-foreground">
            This installation does not use invitation links. Ask a workspace admin to add your account.
        </p>
    </div>
);

export const CreateWorkspaceDialog: FC<{
    open: boolean;
    onOpenChange: (open: boolean) => void;
}> = () => null;

/** The member's role, as a dropdown of every role this admin may grant. */
export function MemberRoleSelect(props: {
    value: string;
    roles: RoleInfo[];
    onChange: (value: string) => void;
    disabled?: boolean;
    ariaLabel?: string;
}) {
    const options = props.roles.filter((role) => role.assignable || role.role === props.value);
    return <Select value={props.value} onValueChange={props.onChange} disabled={props.disabled}>
        <SelectTrigger className="w-36" aria-label={props.ariaLabel}>
            <SelectValue />
        </SelectTrigger>
        <SelectContent>
            {options.map((role) => (
                <SelectItem key={role.role} value={role.role} disabled={!role.assignable}>
                    {roleLabel(role.role)}
                </SelectItem>
            ))}
        </SelectContent>
    </Select>;
}

export const changeMemberRole: (userId: number, role: string) => Promise<{ error?: unknown }> = async (userId, role) => {
    const res = await changeMemberRoleApiV1OrganizationsMembersUserIdPatch({ path: { user_id: userId }, body: { role } });
    return res.error ? { error: res.error } : {};
};

/** Set a new password for a member. Signs out every session of theirs. */
export async function resetMemberPassword(userId: number, password: string): Promise<{ error?: unknown }> {
    const res = await resetMemberPasswordApiV1OrganizationsMembersUserIdPasswordPut({ path: { user_id: userId }, body: { password } });
    return res.error ? { error: res.error } : {};
}

export function LicenseSection() {
    return null;
}
