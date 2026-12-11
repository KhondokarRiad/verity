"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { UserPlus } from "lucide-react";
import { useState } from "react";
import { useToast } from "@/components/toast";
import { Badge, Button, Card, CardHeader, ErrorNote, Loading, PageHeader, Select, TextInput } from "@/components/ui";
import { api } from "@/lib/api";
import { useMe } from "@/lib/hooks";
import type { Role, User } from "@/lib/types";

const ROLE_HELP: Record<Role, string> = {
  viewer: "Browse documents, records and search",
  reviewer: "Upload, correct, approve and reject, cross-verify",
  admin: "Everything, plus delete documents and manage users",
};

export default function UsersPage() {
  const { data: me } = useMe();
  const qc = useQueryClient();
  const toast = useToast();
  const users = useQuery({ queryKey: ["users"], queryFn: () => api<User[]>("/users"), enabled: me?.role === "admin" });
  const [form, setForm] = useState({ email: "", full_name: "", role: "reviewer" as Role, password: "" });
  const create = useMutation({
    mutationFn: () => api<User>("/users", { method: "POST", json: form }),
    onSuccess: () => {
      toast({ tone: "good", title: "User created" });
      setForm({ email: "", full_name: "", role: "reviewer", password: "" });
      qc.invalidateQueries({ queryKey: ["users"] });
    },
  });
  const update = useMutation({
    mutationFn: (v: { id: string; patch: Partial<User> }) => api<User>(`/users/${v.id}`, { method: "PATCH", json: v.patch }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["users"] }),
    onError: (e) => toast({ tone: "bad", title: "Update failed", body: (e as Error).message }),
  });

  if (me && me.role !== "admin") return <ErrorNote error={new Error("Only administrators can manage users.")} />;
  return (
    <div>
      <PageHeader title="Users" subtitle="Role-based access: viewers read, reviewers process and correct, admins manage." />
      <div className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <Card>
          {users.isLoading ? (
            <Loading />
          ) : users.error ? (
            <div className="p-4">
              <ErrorNote error={users.error} />
            </div>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-line text-left text-xs text-ink-2">
                  <th className="px-4 py-2 font-medium">User</th>
                  <th className="px-3 py-2 font-medium">Role</th>
                  <th className="px-4 py-2 text-right font-medium">Access</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {users.data!.map((u) => (
                  <tr key={u.id}>
                    <td className="px-4 py-2.5">
                      <div className="font-medium">{u.full_name || u.email}</div>
                      <div className="text-xs text-ink-2">{u.email}</div>
                    </td>
                    <td className="px-3 py-2.5">
                      <Select
                        label={`Role of ${u.email}`}
                        value={u.role}
                        onChange={(v) => update.mutate({ id: u.id, patch: { role: v as Role } })}
                        options={(["viewer", "reviewer", "admin"] as Role[]).map((r) => ({ value: r, label: r[0].toUpperCase() + r.slice(1) }))}
                      />
                    </td>
                    <td className="px-4 py-2.5 text-right">
                      {u.id === me?.id ? (
                        <Badge tone="accent">You</Badge>
                      ) : (
                        <Button size="sm" variant={u.is_active ? "secondary" : "primary"} onClick={() => update.mutate({ id: u.id, patch: { is_active: !u.is_active } })}>
                          {u.is_active ? "Deactivate" : "Activate"}
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
        <Card>
          <CardHeader title="Add a user" />
          <form
            className="space-y-3 p-4"
            onSubmit={(e) => {
              e.preventDefault();
              create.mutate();
            }}
          >
            <TextInput required type="email" placeholder="Email" label="Email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} className="w-full" />
            <TextInput placeholder="Full name" label="Full name" value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} className="w-full" />
            <Select label="Role" value={form.role} onChange={(v) => setForm({ ...form, role: v as Role })} className="w-full" options={(["viewer", "reviewer", "admin"] as Role[]).map((r) => ({ value: r, label: `${r[0].toUpperCase() + r.slice(1)} — ${ROLE_HELP[r]}` }))} />
            <TextInput required minLength={10} type="password" placeholder="Initial password (10+ characters)" label="Initial password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} className="w-full" autoComplete="new-password" />
            {create.error ? <ErrorNote error={create.error} /> : null}
            <Button type="submit" variant="primary" loading={create.isPending} icon={<UserPlus className="size-4" />} className="w-full">
              Create user
            </Button>
          </form>
        </Card>
      </div>
    </div>
  );
}
