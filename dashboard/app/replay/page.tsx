import FactoryReplay from "../replay";
import { snapshots } from "../factory-data";

export default function ReplayPage() {
  return <FactoryReplay frames={snapshots} />;
}
