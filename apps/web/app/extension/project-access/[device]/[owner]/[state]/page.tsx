import { ProjectAccessScreen } from "../../../../../../features/browser-extension/project-access";

export default async function Page({ params }: {
  params: Promise<{ device: string; owner: string; state: string }>;
}) {
  return <ProjectAccessScreen {...await params} />;
}
