/**
 * Camera / gallery picking + compression before upload.
 *
 * A 4 MB phone photo is roughly 20 seconds of a farmer's data bundle; we resize
 * to 1280 px and re-encode at quality 0.6 (0.45 in low-data mode), which keeps
 * produce photos readable while cutting the upload by ~90%.
 */
import * as ImageManipulator from "expo-image-manipulator";
import * as ImagePicker from "expo-image-picker";

import type { UploadFile } from "../api/client";

export interface PickedImage {
  uri: string;
  width: number;
  height: number;
  fileName: string | null;
}

export interface CompressionOptions {
  lowData?: boolean;
  maxWidth?: number;
}

const DEFAULT_WIDTH = 1280;
const LOW_DATA_WIDTH = 800;

export async function pickFromCamera(): Promise<PickedImage | null> {
  const permission = await ImagePicker.requestCameraPermissionsAsync();
  if (!permission.granted) return null;
  const result = await ImagePicker.launchCameraAsync({
    mediaTypes: ["images"],
    quality: 0.7,
    allowsEditing: false,
    exif: false,
  });
  if (result.canceled || !result.assets[0]) return null;
  const asset = result.assets[0];
  return {
    uri: asset.uri,
    width: asset.width ?? 0,
    height: asset.height ?? 0,
    fileName: asset.fileName ?? null,
  };
}

export async function pickFromLibrary(): Promise<PickedImage | null> {
  const permission = await ImagePicker.requestMediaLibraryPermissionsAsync();
  if (!permission.granted) return null;
  const result = await ImagePicker.launchImageLibraryAsync({
    mediaTypes: ["images"],
    quality: 0.7,
    allowsMultipleSelection: false,
    exif: false,
  });
  if (result.canceled || !result.assets[0]) return null;
  const asset = result.assets[0];
  return {
    uri: asset.uri,
    width: asset.width ?? 0,
    height: asset.height ?? 0,
    fileName: asset.fileName ?? null,
  };
}

/**
 * Compress to a JPEG suitable for POST /listings/{id}/images.
 * Returns a form-data file descriptor; the uri stays local until upload.
 */
export async function compressForUpload(image: PickedImage, options: CompressionOptions = {}): Promise<UploadFile> {
  const maxWidth = options.maxWidth ?? (options.lowData ? LOW_DATA_WIDTH : DEFAULT_WIDTH);
  const context = ImageManipulator.ImageManipulator.manipulate(image.uri);
  const shouldResize = !image.width || image.width > maxWidth;
  if (shouldResize) context.resize({ width: maxWidth });
  const rendered = await context.renderAsync();
  const saved = await rendered.saveAsync({
    compress: options.lowData ? 0.45 : 0.6,
    format: ImageManipulator.SaveFormat.JPEG,
  });
  return {
    uri: saved.uri,
    name: `listing-${Date.now()}.jpg`,
    type: "image/jpeg",
  };
}
