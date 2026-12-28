/**
 * Platform-agnostic Backend HTTP Gateway API contracts
 * (mirrors backend/src/paper_eraser/api/schemas.py and Android core/model/EraseApiModels.kt).
 *
 * Security boundary (docs/kb/03-textin-api-and-security.md):
 * Clients MUST communicate exclusively with the Paper Eraser backend gateway
 * (`/api/v1/*`) and NEVER hold TextIn credentials or call TextIn endpoints directly.
 */

export type EraseMode = 'raw_erase' | 'reconstruct'; // 'reconstruct' is Phase 2 reserved

export type TaskStatus = 'pending' | 'preprocessing' | 'erasing' | 'completed' | 'failed';

export type ImageFormat = 'jpeg' | 'png' | 'webp' | 'bmp' | 'heic';

export type NormalizedOutputImageFormat = 'jpeg' | 'png';

export type BrushToolKind = 'manual_erase' | 'restore_original';

export type AuthRole = 'admin' | 'tester';

export interface AuthUserDTO {
  readonly id: string;
  readonly username: string;
  readonly role: AuthRole;
  readonly is_active: boolean;
}

export interface AuthSessionDTO {
  readonly access_token: string;
  readonly token_type: 'bearer';
  readonly expires_at_epoch_s: number;
  readonly user: AuthUserDTO;
}

export interface LoginRequestDTO {
  readonly username: string;
  readonly password: string;
}

export interface InviteLoginRequestDTO {
  readonly invite_code: string;
  readonly device_label?: string | null;
}

export interface ClientUploadConstraintsDTO {
  readonly max_upload_bytes: number;
  readonly recommended_max_long_edge_px: number;
  readonly recommended_jpeg_quality: number;
  readonly accepted_input_formats: readonly ImageFormat[];
  readonly normalized_output_formats: readonly NormalizedOutputImageFormat[];
  readonly recommend_client_exif_orient: boolean;
}

/** Crop bounds in the rotated image, normalized to [0, 1]. */
export interface NormalizedCropRectDTO {
  readonly left: number;
  readonly top: number;
  readonly right: number;
  readonly bottom: number;
}

export interface PreprocessOptionsDTO {
  readonly auto_orient: boolean;
  readonly auto_crop_dewarp: boolean;
  readonly normalize_size: boolean;
  readonly max_long_edge_px?: number;
  readonly manual_rotation_degrees?: 0 | 90 | 180 | 270 | null;
  readonly manual_crop_rect?: NormalizedCropRectDTO | null;
}

export interface CoordinateSpaceDTO {
  readonly width: number;
  readonly height: number;
  readonly rotation_applied_degrees: 0 | 90 | 180 | 270;
  readonly cropped: boolean;
  readonly dewarped: boolean;
  readonly scale_factor: number;
}

export interface ManualFallbackDTO {
  /** Artifact ID of the TextIn erased image (default visible base layer). */
  readonly erased_artifact_id: string;
  readonly erased_image_url: string;
  /**
   * Artifact ID of the preprocessed canonical image (oriented & cropped original
   * with handwriting intact). Pixel-aligned 1:1 with `erased_image_url` for the
   * local restore brush.
   */
  readonly restore_source_artifact_id: string;
  readonly restore_source_image_url: string;
  readonly coordinate_space: CoordinateSpaceDTO;
  readonly supported_tools: readonly BrushToolKind[];
  readonly recommended_background_hex: string;
}

export interface EraseTimingsDTO {
  readonly preprocess_ms: number;
  readonly provider_ms: number;
  readonly total_ms: number;
}

export interface EraseResponseDTO {
  readonly task_id: string;
  readonly mode: EraseMode;
  readonly status: TaskStatus;
  readonly original_artifact_id: string;
  readonly preprocessed_artifact_id: string;
  readonly erased_artifact_id: string;
  readonly fallback: ManualFallbackDTO;
  readonly provider_name: string;
  readonly provider_request_id: string;
  readonly timings: EraseTimingsDTO;
}

export interface ApiErrorDTO {
  readonly code: string;
  readonly message: string;
  readonly retryable: boolean;
  readonly provider_request_id?: string | null;
}

export interface HealthStatusDTO {
  readonly status: string;
  readonly supported_modes: readonly EraseMode[];
  readonly provider_name: string;
  readonly artifact_url_prefix: string;
  readonly upload_constraints: ClientUploadConstraintsDTO;
}
