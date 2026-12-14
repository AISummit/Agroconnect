/**
 * Expo SDK 58 Babel config.
 * `react-native-worklets/plugin` is required by react-native-reanimated 4 (a
 * peer of expo-router) and must stay last in the plugin list.
 */
module.exports = function (api) {
  api.cache(true);
  return {
    presets: ['babel-preset-expo'],
    plugins: ['react-native-worklets/plugin'],
  };
};
