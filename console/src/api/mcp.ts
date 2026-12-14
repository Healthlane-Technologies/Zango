import { useQuery } from '@tanstack/react-query';
import { api } from './client';

// Agent Mode over MCP (api/platform/agent_mode_admin/v1/mcp_views.py): agents such as Claude or a
// Slack bot that build apps through the MCP endpoint, acting for a person who approved them.

const BASE = '/api/v1/platform/agent-mode/mcp';

export interface McpStatus {
	enabled: boolean;
	public: boolean;
	endpoint_url: string;
	scopes: { value: string; label: string }[];
	is_superadmin: boolean;
}

export interface McpConnection {
	client_id: string;
	name: string;
	scopes: string[];
	/** Empty: every app the person can open. */
	apps: { uuid: string; name: string }[];
	connected_at: string | null;
	last_used_at: string | null;
	active: boolean;
	sessions: number;
}

export interface McpClient {
	client_id: string;
	name: string;
	client_type: 'public' | 'confidential';
	grant_type: string;
	origin: string;
	redirect_hosts: string[];
	created_at: string | null;
	people: number;
	live_tokens: number;
}

export interface McpActivity {
	id: number;
	at: string;
	tool: string;
	ok: boolean;
	status: number;
	message: string;
	user: string;
	client: string;
	app: { uuid: string; name: string } | null;
	session_id: string | null;
}

export type McpAppMode = 'own' | 'selected' | 'all';

export interface McpApiKey {
	id: string;
	name: string;
	/** Start and end of the key; the full value is only shown once, at creation. */
	key_hint: string;
	state: 'active' | 'expired' | 'revoked';
	service_user: string;
	scopes: string[];
	app_mode: McpAppMode;
	apps: { uuid: string; name: string }[];
	expires_at: string | null;
	created_at: string | null;
	created_by: string;
	last_used_at: string | null;
}

export interface McpApiKeysData {
	keys: McpApiKey[];
	service_users: { email: string; name: string; is_superadmin: boolean }[];
	apps: { uuid: string; name: string }[];
}

export interface NewApiKey {
	name: string;
	service_user: string;
	scopes: string[];
	app_mode: McpAppMode;
	app_uuids: string[];
	expires_in_days?: number;
}

export const mcpKeys = {
	apiKeys: ['mcp', 'api-keys'] as const,
	status: ['mcp', 'status'] as const,
	connections: ['mcp', 'connections'] as const,
	clients: ['mcp', 'clients'] as const,
	activity: (appUuid?: string) => ['mcp', 'activity', appUuid ?? ''] as const,
};

export function useMcpStatus() {
	return useQuery({ queryKey: mcpKeys.status, queryFn: () => api<McpStatus>(`${BASE}/status/`) });
}

export function useMcpConnections() {
	return useQuery({
		queryKey: mcpKeys.connections,
		queryFn: () => api<{ connections: McpConnection[] }>(`${BASE}/connections/`),
		select: (d) => d.connections,
	});
}

export function useMcpClients(enabled: boolean) {
	return useQuery({
		queryKey: mcpKeys.clients,
		queryFn: () => api<{ clients: McpClient[] }>(`${BASE}/clients/`),
		select: (d) => d.clients,
		enabled,
	});
}

export function useMcpActivity(appUuid?: string) {
	return useQuery({
		queryKey: mcpKeys.activity(appUuid),
		queryFn: () =>
			api<{ activity: McpActivity[] }>(
				`${BASE}/activity/?limit=50${appUuid ? `&app_uuid=${encodeURIComponent(appUuid)}` : ''}`,
			),
		select: (d) => d.activity,
	});
}

export const disconnectClient = (clientId: string) =>
	api<{ revoked_tokens: number }>(`${BASE}/connections/${encodeURIComponent(clientId)}/`, 'DELETE');

export const removeClient = (clientId: string) =>
	api<{ removed: string }>(`${BASE}/clients/${encodeURIComponent(clientId)}/`, 'DELETE');

export function useMcpApiKeys(enabled: boolean) {
	return useQuery({
		queryKey: mcpKeys.apiKeys,
		queryFn: () => api<McpApiKeysData>(`${BASE}/api-keys/`),
		enabled,
	});
}

/** The full key is in `secret`, and this is the only time it is returned. */
export const createApiKey = (input: NewApiKey) =>
	api<{ key: McpApiKey; secret: string }>(`${BASE}/api-keys/`, 'POST', input);

export const rotateApiKey = (id: string) =>
	api<{ key: McpApiKey; secret: string }>(`${BASE}/api-keys/${id}/rotate/`, 'POST');

export const revokeApiKey = (id: string) =>
	api<{ revoked: string }>(`${BASE}/api-keys/${id}/`, 'DELETE');
