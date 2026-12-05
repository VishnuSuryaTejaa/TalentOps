// The rooms that can be booked, and how many people each one seats.
export const ROOMS = {
  atlas: { name: "Atlas", seats: 6 },
  borealis: { name: "Borealis", seats: 12 },
  cosmos: { name: "Cosmos", seats: 4 },
};

// Looks rooms up. Async because in production the list comes from the facilities service.
export class RoomDirectory {
  constructor(rooms = ROOMS) {
    this.rooms = rooms;
  }

  async get(id) {
    return Object.hasOwn(this.rooms, id) ? this.rooms[id] : null;
  }

  async seats(id) {
    const room = await this.get(id);
    return room ? room.seats : 0;
  }
}
