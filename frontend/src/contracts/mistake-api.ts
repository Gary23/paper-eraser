import type { ImageFormat } from './erase-api';

export type PdfLayoutMode = 'single_column' | 'two_column';

export interface MistakeItemDTO {
  readonly id: string;
  readonly title: string;
  readonly category: string;
  readonly tags: readonly string[];
  readonly practice_count: number;
  readonly correct_count: number;
  readonly image_url: string;
  readonly image_format: ImageFormat;
  readonly width: number;
  readonly height: number;
  readonly file_size_bytes: number;
  readonly created_at_epoch_s: number;
  readonly updated_at_epoch_s: number;
  readonly deleted_at_epoch_s: number | null;
}

export interface MistakeListResponseDTO {
  readonly items: readonly MistakeItemDTO[];
  readonly total: number;
  readonly trashed: boolean;
}

export interface MistakeMetaDTO {
  readonly categories: readonly string[];
  readonly tags: readonly string[];
  readonly preset_categories: readonly string[];
  readonly preset_tags: readonly string[];
  readonly max_pdf_items: number;
}

export interface UpdateMistakeRequestDTO {
  readonly title?: string | null;
  readonly category?: string | null;
  readonly tags?: readonly string[] | null;
  readonly practice_count?: number | null;
  readonly correct_count?: number | null;
}

export interface ExportMistakePdfRequestDTO {
  readonly mistake_ids: readonly string[];
  readonly layout: PdfLayoutMode;
  readonly sheet_title?: string | null;
}

export interface MistakeDeleteResponseDTO {
  readonly id: string;
  readonly status: string;
}
