import FactoryReplay from "./replay";
import { snapshots } from "./factory-data";

export default function Page() {
  return <FactoryReplay frames={snapshots} />;
}
