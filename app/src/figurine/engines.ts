// The image-to-3D engines a figurine can be made with. Both run only on the owner's Mac, through the GKod bridge
// (docs/figurine-bridge.md). TRELLIS.2 is the public engine; Hunyuan is offered only when the bridge on this Mac has
// it set up, because its licence covers the owner's own prints and nothing more.

export type FigurineEngineId = 'trellis' | 'hunyuan';
export type StandMode = 'plinth' | 'flat' | 'parts';
export type StepName = 'cutout' | 'shape' | 'surface' | 'cleanup' | 'check';

export const STEP_NAMES: StepName[] = ['cutout', 'shape', 'surface', 'cleanup', 'check'];

export const STEP_LABELS: Record<StepName, string> = {
  cutout: 'Cutting out the picture',
  shape: 'Making the 3D shape',
  surface: 'Adding the surface',
  cleanup: 'Cleaning up the mesh',
  check: 'Checking it will print',
};

export type FigurineEngine = {
  id: FigurineEngineId;
  // the name in the engine menu
  label: string;
  // its short name in sentences
  short: string;
  // the model's own name, in the steps and in "made by"
  model: string;
  // the model when it also reads extra views
  viewsModel?: string;
  help: string;
  ownerOnly: boolean;
  // seconds each step took in real runs on the owner's Mac (10 Dec 2026), for the estimates
  seconds: Record<StepName, number>;
  // the same with extra views, for an engine that takes them
  viewsSeconds?: Record<StepName, number>;
  // what the shape step says while it runs
  shapeHelp: string;
  surfaceHelp: string;
};

export const FIGURINE_ENGINES: Record<FigurineEngineId, FigurineEngine> = {
  trellis: {
    id: 'trellis',
    label: 'GKod figurine (TRELLIS.2, free to use)',
    short: 'TRELLIS.2',
    model: 'TRELLIS.2',
    help: "MIT licence. It needs Meta's DINOv3 image model, which bans military use. About 15 minutes.",
    ownerOnly: false,
    // the first real job through the engine: cut-out 7 s, shape 720 s (with no other GPU job), remesh 81 s, clean-up 81 s
    seconds: { cutout: 7, shape: 720, surface: 81, cleanup: 81, check: 3 },
    shapeHelp: 'TRELLIS.2 guesses the whole shape, back included. It reports no progress, so this time is an estimate.',
    surfaceHelp: 'Makes it one closed, watertight mesh',
  },
  hunyuan: {
    id: 'hunyuan',
    label: 'Hunyuan (owner only)',
    short: 'Hunyuan',
    model: 'Hunyuan3D-2mini',
    viewsModel: 'Hunyuan3D-2mv',
    help: "Only on the owner's Mac, for the owner's own prints: its licence allows no more. About 6 minutes, 8 with extra views.",
    ownerOnly: true,
    seconds: { cutout: 6, shape: 189, surface: 129, cleanup: 14, check: 3 },
    viewsSeconds: { cutout: 1, shape: 242, surface: 206, cleanup: 20, check: 8 },
    shapeHelp: 'Hunyuan3D-2mini guesses the whole shape, back included',
    surfaceHelp: 'Turns the shape into a fine mesh',
  },
};

// Carving the painted lines adds about a minute and a half to the clean-up.
export const CARVE_SECONDS = 90;
// Cutting it into pieces adds 6 to 13 minutes after the generator (real runs on the owner's Mac, 11 Dec 2026).
export const PARTS_SECONDS = 570;

// height: mm, the plinth included; chosen before making only for parts, whose pegs must not be rescaled afterwards
export type FigurineSettings = { engine: FigurineEngineId; mode: StandMode; carve: boolean; height: number };

export const DEFAULT_HEIGHT = 95;
export const DEFAULT_SETTINGS: FigurineSettings = { engine: 'trellis', mode: 'plinth', carve: false, height: DEFAULT_HEIGHT };

/** The model that really runs: Hunyuan3D-2mv when Hunyuan gets extra views. */
export function modelName(engine: FigurineEngineId, views: number): string {
  const info = FIGURINE_ENGINES[engine];
  return views > 0 && info.viewsModel ? info.viewsModel : info.model;
}

/** Expected seconds for each step, from real runs, with the carving and any extra views. */
export function stepSeconds(settings: FigurineSettings, views: number): Record<StepName, number> {
  const info = FIGURINE_ENGINES[settings.engine];
  const base = views > 0 && info.viewsSeconds ? info.viewsSeconds : info.seconds;
  return {
    ...base,
    cleanup: base.cleanup + (settings.carve ? CARVE_SECONDS : 0) + (settings.mode === 'parts' ? PARTS_SECONDS : 0),
  };
}

export function totalSeconds(settings: FigurineSettings, views: number): number {
  const each = stepSeconds(settings, views);
  return STEP_NAMES.reduce((sum, name) => sum + each[name], 0);
}

/** "about 15 minutes" */
export function aboutMinutes(seconds: number): string {
  const minutes = Math.max(1, Math.round(seconds / 60));
  return `about ${minutes} minute${minutes === 1 ? '' : 's'}`;
}

/** What each step does, under its name. */
export function stepHelp(name: StepName, settings: FigurineSettings, views: number): string {
  const info = FIGURINE_ENGINES[settings.engine];
  switch (name) {
    case 'cutout':
      return views > 0
        ? `Removes the background from the main picture and ${views} view${views > 1 ? 's' : ''}`
        : 'Removes the background (rembg, U2-Net)';
    case 'shape':
      return views > 0 && info.viewsModel ? `${info.viewsModel} builds it from your real views` : info.shapeHelp;
    case 'surface':
      return info.surfaceHelp;
    case 'cleanup': {
      if (settings.mode === 'parts') {
        return `Cuts it into pieces that each print with no supports, joined by pegs${settings.carve ? ', after carving the painted lines' : ''}`;
      }
      const pose = settings.mode === 'flat' ? 'lays it in the pose with the least overhang' : 'stands it on an oval plinth';
      return `Keeps the main piece at 300,000 triangles, ${pose}${settings.carve ? ', carves the painted lines' : ''}`;
    }
    case 'check':
      return 'Closed, fits, sits flat, overhangs';
  }
}

/**
 * The engines this Mac's bridge offers, in menu order: those it has set up, TRELLIS.2 first; Hunyuan only when the
 * bridge has it. A bridge that names no engines runs one, shown as TRELLIS.2.
 */
export function offeredEngines(bridgeEngines: { name: string }[] | null): FigurineEngineId[] {
  const names = new Set((bridgeEngines ?? []).map((engine) => engine.name));
  const offered = (['trellis', 'hunyuan'] as const).filter((id) => names.has(id));
  return offered.length > 0 ? offered : ['trellis'];
}

/** The engine a figurine starts with: Hunyuan when this Mac's bridge has it (the owner's demos), else TRELLIS.2, the
 * public engine, so the public site is as it was. */
export function defaultEngine(offered: FigurineEngineId[]): FigurineEngineId {
  return offered.includes('hunyuan') ? 'hunyuan' : (offered[0] ?? 'trellis');
}

/** The engine a job uses: the one picked, if this bridge offers it, else the default. */
export function chosenEngine(picked: FigurineEngineId | null, bridgeEngines: { name: string }[] | null): FigurineEngineId {
  const offered = offeredEngines(bridgeEngines);
  return picked && offered.includes(picked) ? picked : defaultEngine(offered);
}

/** Whether the chosen engine on this bridge reads extra views. */
export function takesViews(engine: FigurineEngineId, bridgeEngines: { name: string; views: boolean }[] | null): boolean {
  return Boolean(bridgeEngines?.find((item) => item.name === engine)?.views);
}
