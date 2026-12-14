import { JobScreen } from '../figurine/JobScreen';
import { PictureScreen } from '../figurine/PictureScreen';

/** Step 1 of 2: the picture and how to make it. */
export function FigurinePage() {
  return <PictureScreen />;
}

/** Step 2 of 2 and the result, for one job on the bridge. */
export function FigurineJobPage({ jobId }: { jobId: string }) {
  return <JobScreen jobId={jobId} />;
}
