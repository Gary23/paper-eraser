/**
 * Platform-agnostic three-layer Canvas compositor contract for Manual Brush Fallback.
 *
 * Rendering semantics (mirrored by Android Canvas / Skia `FallbackLayerComposer`):
 *   1. Draw `erasedBaseImage` (TextIn output) onto the target `CanvasSurface` under `ViewportTransform`.
 *   2. Replay `manual_patch` strokes in chronological order in CanonicalCoordinateSpace:
 *      - `manual_erase`:     paint paper-white or locally sampled paper background
 *                            over missed pencil/ghosting areas.
 *      - `restore_original`: clip/mask along the stroke path and copy aligned pixels
 *                            from `restoreSourceImage` (preprocessed canonical original).
 *   3. Support fixed-portrait `hold_to_compare` / `toggle` comparison against `restoreSourceImage`.
 */

import type {
  BrushStroke,
  CanvasSurface,
  ComparisonMode,
  ExportCompositeOptions,
  ExportedAsset,
  FallbackCanvasDocument,
  ViewportTransform,
} from '../contracts/canvas-fallback';

export interface LayerComposer {
  /** Mount onto a platform-agnostic rendering surface sized to portrait viewport bounds. */
  mount(surface: CanvasSurface, doc: FallbackCanvasDocument): Promise<void>;
  /** Render the composite of erased base + ordered manual strokes under viewport transform. */
  render(
    strokes: readonly BrushStroke[],
    viewport: ViewportTransform,
    comparisonMode?: ComparisonMode,
    showingOriginal?: boolean,
  ): void;
  /** Export the flattened final clean paper image as a platform-agnostic binary asset. */
  exportComposite(options: ExportCompositeOptions): Promise<ExportedAsset>;
  /** Release loaded decoded bitmaps / offscreen rendering buffers. */
  dispose(): void;
}

/**
 * Phase 1 architecture skeleton stub for platform-agnostic layer compositing.
 */
export class PlatformLayerComposerStub implements LayerComposer {
  public async mount(_surface: CanvasSurface, _doc: FallbackCanvasDocument): Promise<void> {
    // TODO(phase1-impl): Preload `erasedBaseImageUrl` and `restoreSourceImageUrl`
    // into offscreen bitmaps matching `doc.coordinateSpace` width/height.
    throw new Error('PlatformLayerComposerStub.mount is not implemented in Phase 1 skeleton.');
  }

  public render(
    _strokes: readonly BrushStroke[],
    _viewport: ViewportTransform,
    _comparisonMode: ComparisonMode = 'hold_to_compare',
    _showingOriginal = false,
  ): void {
    // TODO(phase1-impl): Composite erased base + manual_erase + restore_original masks.
    throw new Error('PlatformLayerComposerStub.render is not implemented in Phase 1 skeleton.');
  }

  public async exportComposite(_options: ExportCompositeOptions): Promise<ExportedAsset> {
    // TODO(phase1-impl): Flatten final canonical image into PNG/JPEG bytes.
    throw new Error(
      'PlatformLayerComposerStub.exportComposite is not implemented in Phase 1 skeleton.',
    );
  }

  public dispose(): void {
    // TODO(phase1-impl): Clean up offscreen buffers and decoded image resources.
  }
}
