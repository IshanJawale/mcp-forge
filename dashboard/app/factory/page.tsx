import FactoryReplay from "../replay";
import { snapshots } from "../factory-data";

export default function FactoryPage() {
  return <FactoryReplay frames={snapshots} />;
}
