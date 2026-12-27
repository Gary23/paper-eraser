/**
 * Platform-agnostic Backend Proxy Gateway client interface and Phase 1 skeleton stub.
 *
 * Security rule: NEVER call TextIn endpoints directly from any client (Android or TS).
 * All requests go through the Paper Eraser backend gateway (`/api/v1/*`).
 */

import type {
  EraseMode,
  EraseResponseDTO,
  HealthStatusDTO,
  PreprocessOptionsDTO,
} from '../contracts/erase-api';

/** Platform-agnostic binary image transfer object (replaces browser `Blob`). */
export interface BinaryPayload {
  readonly bytes: Uint8Array;
  readonly mimeType: string;
  readonly filename: string;
}

/** Platform-agnostic request cancellation contract (replaces browser `AbortSignal`). */
export interface CancellationSignal {
  readonly aborted: boolean;
}

export interface SubmitEraseParams {
  readonly payload: BinaryPayload;
  /** Optional client-generated task ID enabling background/weak-network recovery. */
  readonly taskId?: string;
  readonly mode?: EraseMode;
  readonly preprocessOptions?: Partial<PreprocessOptionsDTO>;
  readonly signal?: CancellationSignal;
}

export interface EraseApiClient {
  checkHealth(signal?: CancellationSignal): Promise<HealthStatusDTO>;
  submitErase(params: SubmitEraseParams): Promise<EraseResponseDTO>;
  /** Recover a task result after mobile backgrounding / weak-network disconnect. */
  getTaskResult(taskId: string, signal?: CancellationSignal): Promise<EraseResponseDTO>;
  /** Fetch an ephemeral preprocessed or erased artifact binary via backend gateway. */
  fetchArtifact(artifactUrl: string, signal?: CancellationSignal): Promise<BinaryPayload>;
}

/**
 * Platform-agnostic skeleton HTTP client targeting the backend gateway (`/api/v1`).
 */
export class GatewayEraseApiClientStub implements EraseApiClient {
  private readonly baseUrl: string;

  constructor(baseUrl = '/api/v1') {
    this.baseUrl = baseUrl.replace(/\/+$/, '');
  }

  public get gatewayBaseUrl(): string {
    return this.baseUrl;
  }

  public async checkHealth(_signal?: CancellationSignal): Promise<HealthStatusDTO> {
    // TODO(phase1-impl): Implement GET `${this.baseUrl}/health` with error parsing.
    throw new Error('GatewayEraseApiClientStub.checkHealth is a Phase 1 architecture stub.');
  }

  public async submitErase(_params: SubmitEraseParams): Promise<EraseResponseDTO> {
    // TODO(phase1-impl): Implement multipart POST `${this.baseUrl}/erase`
    // and map non-2xx responses into typed ApiErrorDTO errors.
    throw new Error('GatewayEraseApiClientStub.submitErase is a Phase 1 architecture stub.');
  }

  public async getTaskResult(
    _taskId: string,
    _signal?: CancellationSignal,
  ): Promise<EraseResponseDTO> {
    // TODO(phase1-impl): Implement GET `${this.baseUrl}/tasks/${taskId}` for background recovery.
    throw new Error('GatewayEraseApiClientStub.getTaskResult is a Phase 1 architecture stub.');
  }

  public async fetchArtifact(
    _artifactUrl: string,
    _signal?: CancellationSignal,
  ): Promise<BinaryPayload> {
    // TODO(phase1-impl): Stream binary artifact bytes from resolved gateway artifact URL.
    throw new Error('GatewayEraseApiClientStub.fetchArtifact is a Phase 1 architecture stub.');
  }
}
