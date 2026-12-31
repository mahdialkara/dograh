import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import APIKeysPage from './page';

const state = vi.hoisted(() => ({
    auth: { user: { id: 'user' }, loading: false, getAccessToken: vi.fn(), redirectToLogin: vi.fn() },
    appConfig: { config: { deploymentMode: 'cloud' } as { deploymentMode: string } | null, loading: false },
    getApiKeys: vi.fn(),
}));

vi.mock('@/lib/auth', () => ({ useAuth: () => state.auth }));
vi.mock('@/context/AppConfigContext', () => ({ useAppConfig: () => state.appConfig }));
vi.mock('@/hooks/useOrganizationTimezone', () => ({ useOrganizationTimezone: () => 'UTC' }));
vi.mock('@/lib/logger', () => ({ default: { debug: vi.fn() } }));
vi.mock('@/client/sdk.gen', () => ({
    getApiKeysApiV1UserApiKeysGet: state.getApiKeys,
    createApiKeyApiV1UserApiKeysPost: vi.fn(),
    archiveApiKeyApiV1UserApiKeysApiKeyIdDelete: vi.fn(),
    reactivateApiKeyApiV1UserApiKeysApiKeyIdReactivatePut: vi.fn(),
}));

beforeEach(() => {
    vi.resetAllMocks();
    state.appConfig.config = { deploymentMode: 'cloud' };
    state.appConfig.loading = false;
    state.auth.getAccessToken.mockResolvedValue('access-token');
    state.getApiKeys.mockResolvedValue({ data: [] });
});

describe('deployment-specific key management', () => {
    it('keeps local API key controls but omits service keys and their requests on OSS', async () => {
        state.appConfig.config = { deploymentMode: 'oss' };
        render(<APIKeysPage />);
        await screen.findByText('No API keys found');
        expect(screen.getByText('Manage API keys for accessing this AfriVoiceAgents installation.')).toBeDefined();
        expect(screen.queryByRole('button', { name: 'Create Service Key' })).toBeNull();
        expect(screen.queryByRole('link', { name: 'Connect your Dograh account' })).toBeNull();

        fireEvent.click(screen.getByRole('button', { name: 'Create New Key' }));
        expect(screen.getByRole('dialog', { name: 'Create New API Key' })).toBeDefined();
        fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
        fireEvent.click(screen.getByRole('button', { name: 'Show Archived' }));
        await waitFor(() => expect(state.getApiKeys).toHaveBeenLastCalledWith({
            query: { include_archived: true }, headers: { Authorization: 'Bearer access-token' },
        }));
    });

    it('does not assume cloud when deployment configuration is unavailable', async () => {
        state.appConfig.config = null;
        render(<APIKeysPage />);
        await screen.findByText('No API keys found');
    });
});
