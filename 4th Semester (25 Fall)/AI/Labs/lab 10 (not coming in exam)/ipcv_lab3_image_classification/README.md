
# IPCV Lab 3 – Binary Image Classification (Two Classes)

Folder structure:

- `data/class_A/` → Put images of **Class A** here (e.g., flowers)
- `data/class_B/` → Put images of **Class B** here (e.g., buildings)

You should add at least:
- 15–20 images per class for a small demo
- Preferably 50+ images per class for better results

Supported formats: `.jpg`, `.jpeg`, `.png`, `.bmp`

The notebook `ipcv_lab3_image_classification.ipynb` will:
- Load images from these folders
- Resize them to a fixed size
- Convert to grayscale
- Flatten them into feature vectors
- Train a simple k-NN classifier
- Evaluate accuracy on a test split
