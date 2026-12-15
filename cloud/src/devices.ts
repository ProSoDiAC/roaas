// The Crow files each device's job API serves (D41): one Worker per device, chosen by its ROBOT_ID. The DOBOT CR3A's
// files stay where they always were (crow/); another device's live in crow/devices/<id>/, written by
// `roaas offers build --robot <id> --out crow/devices/<id>` (provider/roaas/cli.py).
import type { Pricing } from './order';
import cr3aOffers from '../../crow/offers.json';
import cr3aPricing from '../../crow/pricing.json';
import starlingOffers from '../../crow/devices/modalai_starling_2/offers.json';
import starlingPricing from '../../crow/devices/modalai_starling_2/pricing.json';

const DEVICES: Record<string, { offers: unknown; pricing: Pricing }> = {
  dobot_cr3a: { offers: cr3aOffers, pricing: cr3aPricing as Pricing },
  modalai_starling_2: { offers: starlingOffers, pricing: starlingPricing as Pricing },
};

/** The device's catalogue and prices. An unknown ROBOT_ID gets an empty catalogue and no prices (no quote). */
export function deviceFiles(robotId: string): { offers: unknown; pricing: Pricing } {
  return DEVICES[robotId] ?? { offers: { provider: 'ROaaS', offers: [] }, pricing: { token: 'PLACEHOLDER' } };
}
