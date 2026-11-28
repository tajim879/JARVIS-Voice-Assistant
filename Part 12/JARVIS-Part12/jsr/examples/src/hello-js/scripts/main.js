// Example JSR JavaScript extension. Only the jarvis.* API is available (no require/process/fetch).
module.exports = {
  onLaunch: async () => { console.log('Hello JS started'); return true; },
  greet: async (args) => {
    const name = String((args && args.name) || 'friend').slice(0, 40);
    const count = ((await jarvis.memory.read('count')) || 0) + 1;
    await jarvis.memory.write('count', count);
    await jarvis.notification.send({ title: 'Hello ' + name, body: 'Greeting number ' + count });
    return { greeting: 'Hello, ' + name + '!', count: count };
  }
};
