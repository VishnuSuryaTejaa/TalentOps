// An error with the HTTP status the client should get; the app's error handler sends it.
export class HttpError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}
